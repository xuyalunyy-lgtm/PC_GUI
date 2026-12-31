#include "window.h"
#include "catalog.h"
#include "draft_store.h"
#include "exporter.h"
#include "project_store.h"
#include "resource_panel.h"
#include "simulator.h"

#include <QApplication>
#include <QDialog>
#include <QDir>
#include <QDirIterator>
#include <QDockWidget>
#include <QDragEnterEvent>
#include <QFile>
#include <QFileInfo>
#include <QMap>
#include <QMenu>
#include <QMenuBar>
#include <QMimeData>
#include <QMouseEvent>
#include <QPointer>
#include <QSettings>
#include <QSignalSpy>
#include <QStatusBar>
#include <QTemporaryDir>
#include <QTabBar>
#include <QTest>
#include <QTextBrowser>
#include <QTimer>
#include <QToolBar>
#include <functional>

using namespace studio;

namespace {
// The example (320 × 240, LVGL 9.5.0, two pages) with a small image and two
// export targets. Each target says something about the display of its board
// that a build on this computer must not take over.
QJsonObject design() {
    auto project = exampleProject();
    auto pages = project["pages"].toArray();
    auto first = pages[0].toObject();
    auto icon = makeWidget("icon", "image", {268, 4, 8, 8});
    // Half-transparent, and no two pixels alike: how they blend into the page
    // depends on the layout the images are stored in.
    QByteArray rgba;
    for (int i = 0; i < 64; ++i) {
        const char pixel[] = {char(7 + 3 * i), char(3 + 2 * i), char(250 - 3 * i), char(64 + 2 * i)};
        rgba.append(pixel, 4);
    }
    icon["pixels"] = QString::fromLatin1(rgba.toBase64());
    icon["imageWidth"] = 8;
    icon["imageHeight"] = 8;
    auto widgets = first["widgets"].toArray();
    widgets.append(icon);
    first["widgets"] = widgets;
    pages[0] = first;
    project["pages"] = pages;
    project["targets"] =
        QJsonArray{QJsonObject{{"name", "small"}, {"width", 240}, {"height", 160}, {"colorDepth", 32}},
                   QJsonObject{{"name", "legacy"},
                               {"lvgl", "8.4.0"},
                               {"width", 200},
                               {"height", 150},
                               {"colorDepth", 16},
                               {"swap16", true}}};
    return project;
}

// What choosing an entry of the selector does. An empty name is the project itself.
void pick(QComboBox *selector, const QString &name) {
    const int row = selector->findData(name);
    QVERIFY2(row >= 0, qPrintable(name));
    selector->setCurrentIndex(row);
    emit selector->activated(row);
}

// Every file below a folder, by its path from there.
QMap<QString, QByteArray> tree(const QString &root) {
    QMap<QString, QByteArray> files;
    QDirIterator it(root, QDir::Files | QDir::Hidden, QDirIterator::Subdirectories);
    while (it.hasNext()) {
        QFile file(it.next());
        if (file.open(QIODevice::ReadOnly))
            files.insert(QDir(root).relativeFilePath(file.fileName()), file.readAll());
    }
    return files;
}

QAction *actionNamed(Window &window, const QString &text) {
    for (auto action : window.findChildren<QAction *>())
        if (action->text() == text)
            return action;
    return nullptr;
}
} // namespace

class TargetViewTests : public QObject {
    Q_OBJECT
    QTemporaryDir settingsHome;

private slots:
    void initTestCase() {
        QVERIFY(settingsHome.isValid());
        QSettings::setDefaultFormat(QSettings::IniFormat);
        QSettings::setPath(QSettings::IniFormat, QSettings::UserScope, settingsHome.path());
        QCoreApplication::setOrganizationName("StudioQA");
        QCoreApplication::setApplicationName("TargetViewQA");
    }

    // What is shown and measured is the target. The project is as it was.
    void viewShowsTheTarget() {
        Document doc;
        QString error;
        QVERIFY2(doc.load(design(), &error), qPrintable(error));
        QVERIFY(doc.select("title"));
        QVERIFY(doc.changeWidget({{"text", "客厅"}}));
        const auto project = doc.project();
        const auto scene = doc.resolvedProject();
        QVERIFY(doc.viewTarget().isEmpty() && !doc.readOnly() && doc.readOnlyNotice().isEmpty());
        QCOMPARE(doc.shownProject(), project);
        QCOMPARE(doc.hostProject(), project);
        QSignalSpy views(&doc, &Document::viewTargetChanged);
        QSignalSpy resets(&doc, &Document::resetView);
        QSignalSpy contents(&doc, &Document::contentChanged);
        QSignalSpy steps(&doc.undo, &QUndoStack::indexChanged);
        QSignalSpy cleans(&doc.undo, &QUndoStack::cleanChanged);
        const auto revision = doc.revision(), edits = doc.projectRevision(), generation = doc.generation();

        QVERIFY(doc.setViewTarget("small"));
        QCOMPARE(doc.viewTarget(), QString("small"));
        QVERIFY(doc.readOnly());
        QCOMPARE(doc.readOnlyNotice(), QString("正在查看导出目标 small，只读；切回“工程本身”后可编辑"));
        QCOMPARE(views.size(), 1);
        QCOMPARE(resets.size(), 1);
        QVERIFY(doc.revision() != revision);
        // The same LVGL: the preview keeps its process.
        QCOMPARE(doc.generation(), generation);
        const auto small = targetProject(project, "small");
        QCOMPARE(doc.shownProject(), small);
        QCOMPARE(doc.resolvedProject(), resolveProject(small, &error));
        QVERIFY2(error.isEmpty(), qPrintable(error));
        QCOMPARE(doc.size(), QSize(240, 160));
        QCOMPARE(doc.version(), QString("9.5.0"));
        // Page and selection carry over, at the place the target gives them.
        QCOMPARE(doc.pageId(), QString("home"));
        QCOMPARE(doc.selection(), QString("title"));
        QCOMPARE(doc.selectedWidget()["text"].toString(), QString("客厅"));
        QCOMPARE(doc.selectedWidget()["w"].toInt(), 210);
        QCOMPARE(doc.selectedWidget()["fontSize"].toInt(), 11);
        // A project of its own with the settings of the target shows the same.
        Document alone;
        QVERIFY2(alone.load(small, &error), qPrintable(error));
        QCOMPARE(doc.page(), alone.page());
        QCOMPARE(doc.widgets(), alone.widgets());
        QCOMPARE(doc.renderList(), alone.renderList());
        QCOMPARE(doc.sourceWidget("title"), alone.sourceWidget("title"));
        // The builds on this computer get the target without what is only
        // true of the display of the board.
        auto host = small;
        host["target"] = QJsonObject{{"name", "small"}};
        QCOMPARE(small["target"].toObject()["colorDepth"].toInt(), 32);
        QCOMPARE(doc.hostProject(), host);
        const auto snapshot = doc.verificationSnapshot();
        QCOMPARE(snapshot->project(), host);
        QCOMPARE(snapshot->size(), QSize(240, 160));
        QCOMPARE(snapshot->renderList(), doc.renderList());
        QVERIFY(!snapshot->readOnly());

        // Another LVGL: the preview starts the process of that version.
        QVERIFY(doc.setViewTarget("legacy"));
        QCOMPARE(views.size(), 2);
        QVERIFY(doc.generation() != generation);
        QCOMPARE(doc.version(), QString("8.4.0"));
        QCOMPARE(doc.size(), QSize(200, 150));
        const auto legacy = targetProject(project, "legacy");
        QCOMPARE(doc.shownProject(), legacy);
        host = legacy;
        host["target"] = QJsonObject{{"name", "legacy"}};
        QVERIFY(legacy["target"].toObject()["swap16"].toBool());
        QCOMPARE(doc.hostProject(), host);
        QCOMPARE(doc.verificationSnapshot()->version(), QString("8.4.0"));

        // Back to the project itself: exactly what it was.
        const auto other = doc.generation();
        QVERIFY(doc.setViewTarget({}));
        QCOMPARE(views.size(), 3);
        QVERIFY(doc.generation() != other);
        QVERIFY(doc.viewTarget().isEmpty() && !doc.readOnly());
        QCOMPARE(doc.shownProject(), project);
        QCOMPARE(doc.resolvedProject(), scene);
        QCOMPARE(doc.hostProject(), project);
        QCOMPARE(doc.size(), QSize(320, 240));
        // Choosing what is shown already is no change.
        const auto shownRevision = doc.revision();
        QVERIFY(doc.setViewTarget({}));
        QCOMPARE(views.size(), 3);
        QCOMPARE(doc.revision(), shownRevision);

        // None of it was an edit.
        QCOMPARE(doc.project(), project);
        QCOMPARE(doc.projectRevision(), edits);
        QVERIFY(contents.isEmpty() && steps.isEmpty() && cleans.isEmpty());
        QCOMPARE(doc.undo.count(), 1);
        QCOMPARE(doc.undo.index(), 1);
        QVERIFY(doc.dirty());
        doc.undo.undo();
        QVERIFY(!doc.dirty());
        QCOMPARE(doc.selectedWidget()["text"].toString(), QString("设备温度"));
    }

    void refusesWhatCannotBeShown() {
        // Pixels without a size of their own have the size of their widget:
        // at another screen size the two no longer match.
        auto project = design();
        auto pages = project["pages"].toArray();
        auto first = pages[0].toObject();
        auto raw = makeWidget("raw", "image", {4, 220, 4, 4});
        raw["pixels"] = QString::fromLatin1(QByteArray(64, char(255)).toBase64());
        auto widgets = first["widgets"].toArray();
        widgets.append(raw);
        first["widgets"] = widgets;
        pages[0] = first;
        project["pages"] = pages;
        Document doc;
        QString error;
        QVERIFY2(doc.load(project, &error), qPrintable(error));
        QSignalSpy views(&doc, &Document::viewTargetChanged);
        QSignalSpy messages(&doc, &Document::message);
        const auto revision = doc.revision();
        QVERIFY(!doc.setViewTarget("small"));
        QCOMPARE(messages.size(), 1);
        QVERIFY2(messages.first().first().toString().startsWith("导出目标 small 无法显示："),
                 qPrintable(messages.first().first().toString()));
        messages.clear();
        QVERIFY(!doc.setViewTarget("absent"));
        QCOMPARE(messages.size(), 1);
        QCOMPARE(messages.first().first().toString(), QString("导出目标 absent 已不存在"));
        QVERIFY(views.isEmpty() && doc.viewTarget().isEmpty());
        QCOMPARE(doc.revision(), revision);
        QCOMPARE(doc.shownProject(), doc.project());

        // Without that image the target can be shown.
        QVERIFY(doc.select("raw") && doc.removeWidget());
        QVERIFY(doc.setViewTarget("small"));
        QCOMPARE(views.size(), 1);
        // Not from within a try-out, which runs what was shown when it began.
        messages.clear();
        doc.run();
        QVERIFY(!doc.setViewTarget({}));
        doc.pause();
        QVERIFY(!doc.setViewTarget("legacy"));
        doc.stop(false);
        QCOMPARE(messages.size(), 2);
        QCOMPARE(messages.first().first().toString(), QString("请先停止试运行，再切换要查看的导出目标。"));
        QCOMPARE(doc.viewTarget(), QString("small"));
        QCOMPARE(views.size(), 1);

        // An undo behind the view brings the image back: the view cannot
        // follow, and shows the project itself.
        messages.clear();
        doc.undo.undo();
        QVERIFY(doc.viewTarget().isEmpty() && !doc.readOnly());
        QCOMPARE(views.size(), 2);
        QCOMPARE(messages.size(), 1);
        const auto lost = messages.first().first().toString();
        QVERIFY2(lost.startsWith("导出目标 small 无法显示：") && lost.endsWith("，已回到工程本身。"),
                 qPrintable(lost));
        QCOMPARE(doc.project(), project);
        QCOMPARE(doc.shownProject(), project);
        QCOMPARE(doc.size(), QSize(320, 240));
    }

    // Every entry point of the document that edits: refused in the view of a
    // target, and working in the project itself.
    void everyEditIsRefused() {
        using Action = std::function<bool(Document &)>;
        struct Step {
            const char *name;
            Action prepare, act;
            bool edits;
        };
        QString instance, component;
        QList<Step> steps;
        const auto step = [&steps](const char *name, Action prepare, Action act, bool edits = true) {
            steps.append(Step{name, std::move(prepare), std::move(act), edits});
        };
        const auto select = [](const QString &id) {
            return [id](Document &d) {
                return d.select(id);
            };
        };
        const Action none = [](Document &) {
            return true;
        };
        const Action overridden = [&](Document &d) {
            return d.select(instance + "/title") && d.changeWidget({{"text", "局部"}});
        };
        step("changeWidget", select("warning"), [](Document &d) { return d.changeWidget({{"text", "改"}}); });
        step("toggleLayer", none, [](Document &d) { return d.toggleLayer("warning", "locked"); });
        step("setPageLayout", none, [](Document &d) { return d.setPageLayout({{"gap", 4}}); });
        step("moveSelection", select("warning"), [](Document &d) { return d.moveSelection({3, 4}); });
        step("setAnchor", select("warning"), [](Document &d) { return d.setAnchor("center", "center"); });
        step("resizeSelection", select("warning"),
             [](Document &d) { return d.resizeSelection({20, 105, 200, 30}); });
        step(
            "alignSelection", [](Document &d) { return d.selectMany({"icon", "warning"}); },
            [](Document &d) { return d.alignSelection(Qt::AlignLeft); });
        step("addWidget", none, [](Document &d) { return d.addWidget("label"); });
        step("copySelection", select("warning"), [](Document &d) { return d.copySelection(); }, false);
        step(
            "pasteSelection", [](Document &d) { return d.select("warning") && d.copySelection(); },
            [](Document &d) { return d.pasteSelection(); });
        step("duplicateSelection", select("warning"), [](Document &d) { return d.duplicateSelection(); });
        step("dropControl", none, [](Document &d) { return d.dropControl("label", {40, 30}); });
        step("insertComponent", none, [&](Document &d) { return d.insertComponent(component); });
        step("updateDefinition", none, [&](Document &d) {
            const auto definition = d.project()["components"].toArray().first().toObject();
            return d.updateDefinition(component, "页眉", definition["widgets"].toArray());
        });
        step(
            "removeDefinition", [&](Document &d) { return d.select(instance) && d.detachComponent(); },
            [&](Document &d) { return d.removeDefinition(component); });
        step("removeWidget", select("warning"), [](Document &d) { return d.removeWidget(); });
        step("reorder", select("warning"), [](Document &d) { return d.reorder(1); });
        step(
            "groupSelection", [](Document &d) { return d.selectMany({"warning", "navigate"}); },
            [](Document &d) { return d.groupSelection("absolute"); });
        step(
            "detachComponent", [&](Document &d) { return d.select(instance); },
            [](Document &d) { return d.detachComponent(); });
        step("clearOverride", overridden, [](Document &d) { return d.clearOverride(); });
        step("publishOverride", overridden, [](Document &d) { return d.publishOverride(); });
        step("addPage", none, [](Document &d) { return d.addPage(); });
        step("configurePage", none,
             [](Document &d) { return d.configurePage("首页", "#102030", true, {320, 240}); });
        step("removePage", none, [](Document &d) { return d.removePage(); });
        step("changeProject", none, [](Document &d) { return d.changeProject({{"keepParents", 2}}); });

        for (const auto &entry : steps) {
            // Each on a design of its own: the example with a component.
            Document doc;
            QVERIFY2(doc.load(design()), entry.name);
            QVERIFY2(doc.selectMany({"title", "reading"}) && doc.groupSelection("absolute", "头部"),
                     entry.name);
            instance = doc.selection();
            component = doc.selectedWidget()["componentId"].toString();
            QVERIFY2(!component.isEmpty() && entry.prepare(doc), entry.name);
            const auto project = doc.project();
            const int count = doc.undo.count(), index = doc.undo.index();

            QVERIFY2(doc.setViewTarget("small"), entry.name);
            const auto shown = doc.shownProject();
            QSignalSpy messages(&doc, &Document::message);
            QSignalSpy contents(&doc, &Document::contentChanged);
            QVERIFY2(!entry.act(doc), entry.name);
            QVERIFY2(doc.project() == project && doc.shownProject() == shown, entry.name);
            QVERIFY2(doc.undo.count() == count && doc.undo.index() == index && doc.dirty(), entry.name);
            QVERIFY2(contents.isEmpty(), entry.name);
            // Told once, and why.
            QVERIFY2(messages.size() == 1 && messages.first().first().toString() == doc.readOnlyNotice(),
                     entry.name);

            QVERIFY2(doc.setViewTarget({}), entry.name);
            QVERIFY2(doc.project() == project && doc.undo.count() == count, entry.name);
            QVERIFY2(entry.act(doc), entry.name);
            QVERIFY2((doc.project() != project) == entry.edits, entry.name);
            QVERIFY2(doc.undo.count() == count + (entry.edits ? 1 : 0), entry.name);
        }

        // Nothing moves, and a refused addition has not used up an id.
        Document doc;
        QVERIFY(doc.load(design()));
        QVERIFY(doc.canMove("warning"));
        QVERIFY(doc.setViewTarget("small"));
        QVERIFY(!doc.canMove("warning"));
        QVERIFY(!doc.addWidget("label") && !doc.dropControl("label", {40, 30}) && !doc.addPage());
        QVERIFY(doc.setViewTarget({}));
        QVERIFY(doc.canMove("warning"));
        QVERIFY(doc.addWidget("label"));
        QCOMPARE(doc.selection(), QString("label1"));
        QVERIFY(doc.addPage());
        QCOMPARE(doc.pageId(), QString("page1"));
    }

    void tryOutKeepsTheView() {
        Document doc;
        QVERIFY(doc.load(design()));
        QVERIFY(doc.select("warning"));
        QVERIFY(doc.setViewTarget("small"));
        doc.run();
        QCOMPARE(doc.mode(), Document::Running);
        QCOMPARE(doc.size(), QSize(240, 160));
        doc.click("navigate");
        QCOMPARE(doc.pageId(), QString("detail"));
        QCOMPARE(doc.widgetById("confirm")["w"].toInt(), 210);
        // A pause is for editing, and there is nothing to edit here.
        doc.pause();
        QVERIFY(!doc.changeProject({{"keepParents", 2}}));
        doc.stop(false);
        QCOMPARE(doc.viewTarget(), QString("small"));
        QCOMPARE(doc.pageId(), QString("home"));
        QCOMPARE(doc.selection(), QString("warning"));
        QCOMPARE(doc.project(), design());
        QVERIFY(!doc.dirty());
    }

    // The view follows the project while its target is there, and leaves it
    // for the project itself when the target is renamed, removed or replaced.
    void fallsBackWhenTheTargetGoes() {
        auto project = design();
        const auto targets = project["targets"].toArray();
        project.remove("targets");
        auto renamed = targets;
        auto row = renamed[0].toObject();
        row["name"] = "compact";
        renamed[0] = row;
        Document doc;
        QString error;
        QVERIFY2(doc.load(project, &error), qPrintable(error));
        QVERIFY(doc.changeProject({{"targets", targets}})); // small, legacy
        QVERIFY(doc.changeProject({{"targets", renamed}})); // compact, legacy
        QVERIFY(doc.select("title") && doc.changeWidget({{"text", "客厅"}}));
        QSignalSpy views(&doc, &Document::viewTargetChanged);
        QSignalSpy messages(&doc, &Document::message);

        QVERIFY(doc.setViewTarget("legacy"));
        views.clear();
        doc.undo.undo(); // the text
        QCOMPARE(doc.viewTarget(), QString("legacy"));
        QVERIFY(views.isEmpty() && messages.isEmpty());
        QCOMPARE(doc.shownProject(), targetProject(doc.project(), "legacy"));
        QCOMPARE(doc.widgetById("title")["text"].toString(), QString("设备温度"));
        QCOMPARE(doc.size(), QSize(200, 150));

        QVERIFY(doc.setViewTarget("compact"));
        views.clear();
        doc.undo.undo(); // compact is small again
        QVERIFY(doc.viewTarget().isEmpty() && !doc.readOnly());
        QCOMPARE(views.size(), 1);
        QCOMPARE(messages.size(), 1);
        QCOMPARE(messages.takeFirst().first().toString(),
                 QString("导出目标 compact 已不存在，已回到工程本身。"));
        QCOMPARE(doc.shownProject(), doc.project());
        QCOMPARE(doc.size(), QSize(320, 240));
        QCOMPARE(targetNames(doc.project()), QStringList({"small", "legacy"}));

        QVERIFY(doc.setViewTarget("small"));
        views.clear();
        doc.undo.undo(); // no targets
        QVERIFY(doc.viewTarget().isEmpty());
        QCOMPARE(views.size(), 1);
        QCOMPARE(messages.size(), 1);
        QCOMPARE(messages.takeFirst().first().toString(),
                 QString("导出目标 small 已不存在，已回到工程本身。"));
        QCOMPARE(doc.project(), project);
        QCOMPARE(doc.shownProject(), project);
        QVERIFY(!doc.dirty());
        // The targets are back with a redo. The view stays where it is.
        doc.undo.redo();
        QVERIFY(doc.viewTarget().isEmpty() && views.size() == 1 && messages.isEmpty());

        // Another project is shown as itself, also one with a target of that name.
        QVERIFY(doc.setViewTarget("legacy"));
        views.clear();
        QVERIFY(!doc.load(QJsonObject{{"format", 1}}, &error));
        QCOMPARE(doc.viewTarget(), QString("legacy"));
        QVERIFY(views.isEmpty());
        QVERIFY2(doc.load(design(), &error), qPrintable(error));
        QVERIFY(doc.viewTarget().isEmpty() && !doc.readOnly());
        QCOMPARE(views.size(), 1);
        QVERIFY(messages.isEmpty());
        QCOMPARE(doc.shownProject(), doc.project());
        QCOMPARE(doc.version(), QString("9.5.0"));
        QCOMPARE(doc.size(), QSize(320, 240));
        QVERIFY(!doc.dirty());
    }

    // Saving, the autosave and the recovery are about the project.
    void savingAndDraftsKeepTheProject() {
        QTemporaryDir dir;
        QVERIFY(dir.isValid());
        const auto file = dir.filePath("设计.lvgs"), folder = dir.filePath("recovery");
        QString error;
        QJsonObject project;
        {
            Document doc;
            QVERIFY2(doc.load(design(), &error), qPrintable(error));
            DraftStore drafts(doc, folder);
            QSignalSpy saved(&drafts, &DraftStore::saved);
            QVERIFY(doc.select("title") && doc.changeWidget({{"text", "客厅"}}));
            project = doc.project();
            QVERIFY(doc.setViewTarget("small"));
            drafts.saveNow();
            QTRY_COMPARE(saved.size(), 1);
            const auto names = QDir(folder).entryList({"*.lvgs"}, QDir::Files);
            QCOMPARE(names.size(), 1);
            QJsonObject draft;
            QVERIFY2(readProjectFile(QDir(folder).filePath(names.first()), draft, &error), qPrintable(error));
            QCOMPARE(draft, project);
        }
        {
            // Recovered into a window that is looking at a target.
            Document doc;
            QVERIFY2(doc.load(design(), &error), qPrintable(error));
            QVERIFY(doc.setViewTarget("legacy"));
            DraftStore recovery(doc, folder);
            const auto files = recovery.available();
            QCOMPARE(files.size(), 1);
            QVERIFY2(recovery.recover(files.first().fileName(), &error), qPrintable(error));
            QCOMPARE(doc.project(), project);
            QVERIFY(doc.viewTarget().isEmpty() && !doc.readOnly() && doc.dirty());
            QCOMPARE(doc.shownProject(), project);

            QVERIFY(doc.setViewTarget("small"));
            QVERIFY2(doc.save(file, &error), qPrintable(error));
            // Saved is saved. What is viewed stays.
            QVERIFY(!doc.dirty());
            QCOMPARE(doc.viewTarget(), QString("small"));
            QCOMPARE(doc.size(), QSize(240, 160));
        }
        QJsonObject written;
        QVERIFY2(readProjectFile(file, written, &error), qPrintable(error));
        QCOMPARE(written, project);
        QCOMPARE(written["width"].toInt(), 320);
        QVERIFY(written.contains("targets") && !written.contains("target"));
        // The view is not in the file.
        Document reopened;
        QVERIFY2(reopened.open(file, &error), qPrintable(error));
        QCOMPARE(reopened.project(), project);
        QVERIFY(reopened.viewTarget().isEmpty());
    }

    void selectorFollowsTheProject() {
        Window window;
        window.show();
        auto &doc = window.doc;
        auto bar = window.findChild<QToolBar *>("projectToolbar");
        auto selector = window.findChild<QComboBox *>("viewTarget");
        auto notice = window.findChild<QLabel *>("viewTargetStatus");
        QVERIFY(bar && selector && notice);
        const auto holderOf = [](QToolBar *tools, QWidget *widget) -> QAction * {
            for (auto action : tools->actions())
                if (tools->widgetForAction(action) == widget)
                    return action;
            return nullptr;
        };
        auto holder = holderOf(bar, selector);
        QVERIFY(holder);
        // Nothing to choose in a project without targets.
        QVERIFY(!holder->isVisible() && notice->isHidden());
        QCOMPARE(selector->count(), 1);
        QVERIFY(doc.load(design()));
        QVERIFY(holder->isVisible());
        QCOMPARE(selector->count(), 3);
        QCOMPARE(selector->itemText(0), QString("工程本身"));
        QCOMPARE(selector->itemText(1), QString("small"));
        QCOMPARE(selector->itemText(2), QString("legacy"));
        QCOMPARE(selector->currentIndex(), 0);
        // On the tool bar of a window of the default size, with all that was there.
        QTRY_VERIFY(selector->isVisible());
        auto overflow = bar->findChild<QToolButton *>("qt_toolbar_ext_button");
        QVERIFY(overflow && !overflow->isVisible());

        // The list follows the targets of the project.
        auto targets = doc.project()["targets"].toArray();
        targets.append(QJsonObject{{"name", "wide"}, {"width", 480}, {"height", 272}});
        QVERIFY(doc.changeProject({{"targets", targets}}));
        QCOMPARE(selector->count(), 4);
        QCOMPARE(selector->itemText(3), QString("wide"));
        pick(selector, "wide");
        QCOMPARE(doc.viewTarget(), QString("wide"));
        QCOMPARE(selector->currentIndex(), 3);
        QVERIFY(!notice->isHidden());
        QCOMPARE(notice->text(), doc.readOnlyNotice());
        // The target goes with an undo behind the view: back to the project.
        doc.undo.undo();
        QVERIFY(doc.viewTarget().isEmpty());
        QCOMPARE(selector->count(), 3);
        QCOMPARE(selector->currentIndex(), 0);
        QVERIFY(notice->isHidden());
        QCOMPARE(window.statusBar()->currentMessage(), QString("导出目标 wide 已不存在，已回到工程本身。"));
        // Not during a try-out. A choice that is refused all the same leaves
        // the selector on what is shown.
        pick(selector, "small");
        QCOMPARE(selector->currentIndex(), 1);
        doc.run();
        QVERIFY(!selector->isEnabled());
        pick(selector, "legacy");
        QCOMPARE(doc.viewTarget(), QString("small"));
        QCOMPARE(selector->currentIndex(), 1);
        doc.stop(false);
        QVERIFY(selector->isEnabled());
        pick(selector, QString());
        QCOMPARE(selector->currentIndex(), 0);

        // The component editor works on a part of the project, never on a view of it.
        QVERIFY(doc.selectMany({"title", "reading"}) && doc.groupSelection("absolute", "头部"));
        auto open = window.findChild<QAction *>("editDefinition");
        QVERIFY(open);
        bool reached = false, offered = true;
        QTimer::singleShot(80, &window, [&] {
            auto dialog = window.findChild<QDialog *>("definitionDialog");
            if (!dialog)
                return;
            auto editor = dialog->findChild<Window *>();
            auto tools = editor ? editor->findChild<QToolBar *>("projectToolbar") : nullptr;
            auto nested = editor ? editor->findChild<QComboBox *>("viewTarget") : nullptr;
            if (tools && nested && !targetNames(editor->doc.project()).isEmpty()) {
                reached = true;
                if (auto action = holderOf(tools, nested))
                    offered = action->isVisible();
            }
            dialog->reject();
        });
        open->trigger();
        QVERIFY(reached && !offered);

        // Without targets there is nothing to choose again.
        QVERIFY(doc.changeProject({{"targets", QJsonValue::Null}}));
        QVERIFY(!holder->isVisible());
        QCOMPARE(selector->count(), 1);
    }

    void canvasPreviewAndTryOutShowTheTarget() {
        // One more target, with nothing of its own but the layout of its images.
        auto project = design();
        auto targets = project["targets"].toArray();
        targets.append(QJsonObject{{"name", "truecolor"}, {"imageFormat", "argb8888"}});
        project["targets"] = targets;
        Window window;
        window.show();
        auto &doc = window.doc;
        QVERIFY(doc.load(project));
        doc.setZoom(100);
        auto canvas = window.findChild<Canvas *>("designCanvas");
        auto selector = window.findChild<QComboBox *>("viewTarget");
        auto notice = window.findChild<QLabel *>("viewTargetStatus");
        auto width = window.findChild<QSpinBox *>("pageWidth"),
             height = window.findChild<QSpinBox *>("pageHeight");
        QVERIFY(canvas && selector && notice && width && height);
        auto &engine = window.preview;
        QSignalSpy faults(&engine, &Preview::fault);
        QTRY_VERIFY_WITH_TIMEOUT(engine.ready(), 13000);
        // The canvas has a margin of 10 around the screen.
        QCOMPARE(canvas->size(), QSize(340, 260));
        QCOMPARE(engine.image().size(), QSize(320, 240));
        const auto own = engine.image();
        const auto title = window.windowTitle();
        // The frame that a project of its own with the settings of a target gets.
        const auto standalone = [&](const QString &name) {
            Document alone;
            if (!alone.load(targetProject(doc.project(), name)))
                return QImage();
            Preview reference(alone, QApplication::applicationDirPath());
            reference.refresh();
            if (!QTest::qWaitFor([&] { return reference.ready(); }, 13000))
                return QImage();
            return reference.image();
        };

        pick(selector, "small");
        QCOMPARE(doc.viewTarget(), QString("small"));
        QCOMPARE(canvas->size(), QSize(260, 180));
        QVERIFY(!engine.ready());
        QTRY_VERIFY_WITH_TIMEOUT(engine.ready(), 13000);
        QCOMPARE(engine.image().size(), QSize(240, 160));
        QCOMPARE(engine.version(), QString("9.5.0"));
        QCOMPARE(engine.frameContext()["revision"].toInteger(), qint64(doc.revision()));
        QCOMPARE(engine.image(), standalone("small"));
        QVERIFY(!notice->isHidden());
        QCOMPARE(notice->text(), QString("正在查看导出目标 small，只读；切回“工程本身”后可编辑"));
        QCOMPARE(width->value(), 240);
        QCOMPARE(height->value(), 160);
        // Not an edit: the title has no mark of one.
        QCOMPARE(window.windowTitle(), title);
        QVERIFY(!doc.dirty());

        // A try-out runs the target: its button is where the target has it,
        // a place that is empty in the project.
        doc.run();
        QVERIFY(!selector->isEnabled());
        QTRY_VERIFY_WITH_TIMEOUT(engine.ready(), 13000);
        QCOMPARE(engine.image().size(), QSize(240, 160));
        const auto button = doc.widgetById("navigate");
        const QPoint centre(button["x"].toInt() + button["w"].toInt() / 2,
                            button["y"].toInt() + button["h"].toInt() / 2);
        QCOMPARE(centre, QPoint(120, 123));
        QTest::mouseClick(canvas, Qt::LeftButton, Qt::NoModifier, canvas->fromDevice(centre));
        QTRY_COMPARE_WITH_TIMEOUT(doc.pageId(), QString("detail"), 7000);
        doc.stop(false);
        QVERIFY(selector->isEnabled());
        QCOMPARE(doc.viewTarget(), QString("small"));
        QCOMPARE(doc.pageId(), QString("home"));

        // The same screen with another layout for the images: the pixels that
        // are half-transparent blend as that layout does, not as the project's.
        pick(selector, "truecolor");
        QCOMPARE(canvas->size(), QSize(340, 260));
        QTRY_VERIFY_WITH_TIMEOUT(engine.ready(), 13000);
        QCOMPARE(engine.image().size(), QSize(320, 240));
        QCOMPARE(engine.image(), standalone("truecolor"));
        QVERIFY(engine.image() != own);

        pick(selector, "legacy");
        QCOMPARE(canvas->size(), QSize(220, 170));
        QTRY_VERIFY_WITH_TIMEOUT(engine.ready(), 13000);
        QCOMPARE(engine.image().size(), QSize(200, 150));
        QCOMPARE(engine.version(), QString("8.4.0"));
        QCOMPARE(engine.image(), standalone("legacy"));
        QCOMPARE(notice->text(), doc.readOnlyNotice());

        pick(selector, QString());
        QCOMPARE(canvas->size(), QSize(340, 260));
        QTRY_VERIFY_WITH_TIMEOUT(engine.ready(), 13000);
        QCOMPARE(engine.image().size(), QSize(320, 240));
        QCOMPARE(engine.version(), QString("9.5.0"));
        QCOMPARE(engine.image(), own);
        QVERIFY(notice->isHidden());
        QCOMPARE(width->value(), 320);
        QCOMPARE(height->value(), 240);
        QVERIFY2(faults.isEmpty(), faults.isEmpty() ? "" : qPrintable(faults.first().first().toString()));
        QCOMPARE(doc.project(), project);
        QVERIFY(!doc.dirty() && doc.undo.count() == 0);
    }

    // The ways to edit from the window: refused in the view, working after it.
    void windowIsReadOnlyInTheView() {
        Window window;
        window.show();
        window.activateWindow();
        auto &doc = window.doc;
        QVERIFY(doc.load(design()));
        doc.setZoom(100);
        auto canvas = window.findChild<Canvas *>("designCanvas");
        auto selector = window.findChild<QComboBox *>("viewTarget");
        auto layers = window.findChild<QListWidget *>("layers");
        auto library = window.findChild<QListWidget *>("catalog");
        auto components = window.findChild<QListWidget *>("components");
        auto pane = window.findChild<QWidget *>("propertyPane");
        auto pageSettings = window.findChild<QWidget *>("pageInspector");
        auto configuration = window.findChild<QDockWidget *>("configuration");
        auto manageTargets = window.findChild<QPushButton *>("manageTargets");
        auto manageData = window.findChild<QPushButton *>("manageData");
        auto settings = window.findChild<QAction *>("projectSettings");
        auto left = window.findChild<QSpinBox *>("x");
        auto undo = actionNamed(window, "撤销"), redo = actionNamed(window, "重做");
        QVERIFY(canvas && selector && layers && library && components && pane && pageSettings);
        QVERIFY(configuration && manageTargets && manageData && settings && left && undo && redo);
        QList<QMenu *> menus;
        for (auto menu : window.menuBar()->findChildren<QMenu *>())
            if (QStringList{"编辑", "布局", "对齐"}.contains(menu->title()))
                menus.append(menu);
        QCOMPARE(menus.size(), 3);
        QList<QToolButton *> tools;
        for (auto button : window.findChildren<QToolButton *>())
            if (QStringList{"添加页面", "页面操作", "删除选中控件"}.contains(button->accessibleName()))
                tools.append(button);
        QCOMPARE(tools.size(), 3);
        QPushButton *keep = nullptr;
        for (auto button : window.findChildren<QPushButton *>())
            if (button->text() == QString("保存到工程"))
                keep = button;
        QVERIFY(keep);
        // Anything modal that opens here is a failure, not a test that hangs.
        QStringList opened;
        QTimer watch;
        connect(&watch, &QTimer::timeout, &window, [&] {
            if (auto dialog = qobject_cast<QDialog *>(QApplication::activeModalWidget())) {
                opened.append(dialog->objectName() + " " + dialog->windowTitle());
                dialog->reject();
            }
        });
        watch.start(20);
        const auto centre = [&](const QString &id) {
            const auto w = doc.widgetById(id);
            return canvas->fromDevice(
                {w["x"].toInt() + w["w"].toInt() / 2, w["y"].toInt() + w["h"].toInt() / 2});
        };
        const auto drag = [&](const QString &id) {
            const auto from = centre(id);
            QTest::mousePress(canvas, Qt::LeftButton, Qt::NoModifier, from);
            QTest::mouseRelease(canvas, Qt::LeftButton, Qt::NoModifier, from + QPoint(6, 5));
        };
        const auto drop = [&](QPoint at) {
            QMimeData mime;
            mime.setData(Canvas::controlMime, "label");
            const auto point = canvas->fromDevice(at);
            QDragEnterEvent enter(point, Qt::CopyAction, &mime, Qt::LeftButton, Qt::NoModifier);
            QApplication::sendEvent(canvas, &enter);
            if (!enter.isAccepted())
                return false;
            QDropEvent event(point, Qt::CopyAction, &mime, Qt::LeftButton, Qt::NoModifier);
            QApplication::sendEvent(canvas, &event);
            return event.isAccepted();
        };
        const auto lockSecondLayer = [&] {
            const auto rect = layers->visualItemRect(layers->item(1));
            const QPoint point(rect.right() - 12, rect.center().y());
            QTest::mouseMove(layers->viewport(), point);
            QTest::mouseClick(layers->viewport(), Qt::LeftButton, Qt::NoModifier, point);
        };

        QVERIFY(doc.select("navigate"));
        QVERIFY(doc.changeWidget({{"text", "详情"}}));
        const auto project = doc.project();
        const auto unchanged = [&] {
            return doc.project() == project && doc.undo.count() == 1 && doc.undo.index() == 1;
        };
        QVERIFY(pane->isEnabled() && configuration->widget()->isEnabled() && settings->isEnabled());
        QVERIFY(undo->isEnabled() && !redo->isEnabled());
        QCOMPARE(left->value(), 20);

        pick(selector, "small");
        QVERIFY(doc.readOnly());
        const auto notice = doc.readOnlyNotice();
        // The containers of what edits are off as a whole.
        QVERIFY(!pane->isEnabled() && !pageSettings->isEnabled() && !configuration->widget()->isEnabled());
        auto *compression = pageSettings->findChild<QComboBox *>("imageCompression");
        QVERIFY(compression && !compression->isEnabled());
        QVERIFY(!library->isEnabled() && !components->isEnabled());
        QVERIFY(!manageTargets->isEnabled() && !manageData->isEnabled());
        QVERIFY(!settings->isEnabled() && !undo->isEnabled() && !redo->isEnabled());
        for (auto menu : menus)
            QVERIFY2(!menu->isEnabled() && !menu->menuAction()->isEnabled(), qPrintable(menu->title()));
        for (auto button : tools)
            QVERIFY2(!button->isEnabled(), qPrintable(button->accessibleName()));
        // The settings of the project are still those of the project.
        QVERIFY2(settings->toolTip().startsWith("工程设置   LVGL 9.5.0   320 × 240\n"),
                 qPrintable(settings->toolTip()));
        // What is selected is shown as the target has it.
        QCOMPARE(left->value(), 15);
        // A control that is reached all the same: the document refuses.
        left->setValue(40);
        QVERIFY(unchanged());
        QCOMPARE(left->value(), 15);
        QCOMPARE(window.statusBar()->currentMessage(), notice);

        // One widget has no handles and does not follow the pointer.
        drag("navigate");
        QVERIFY(unchanged());
        QCOMPARE(doc.selection(), QString("navigate"));
        // More than one is not picked up either: nothing follows the pointer,
        // and there is no move for the document to refuse when it is let go.
        QTest::mouseClick(canvas, Qt::LeftButton, Qt::NoModifier, centre("reading"));
        QTest::mouseClick(canvas, Qt::LeftButton, Qt::ControlModifier, centre("warning"));
        QCOMPARE(doc.selections(), QStringList({"reading", "warning"}));
        window.statusBar()->clearMessage();
        {
            const auto from = centre("warning");
            const auto moveTo = [&](QPoint point) {
                QMouseEvent move(QEvent::MouseMove, point, canvas->mapToGlobal(point), Qt::NoButton,
                                 Qt::LeftButton, Qt::NoModifier);
                QApplication::sendEvent(canvas, &move);
            };
            QTest::mousePress(canvas, Qt::LeftButton, Qt::NoModifier, from);
            moveTo(from + QPoint(6, 5));
            QCOMPARE(canvas->cursor().shape(), Qt::ArrowCursor);
            const auto still = canvas->grab();
            moveTo(from + QPoint(40, 30));
            QCOMPARE(canvas->cursor().shape(), Qt::ArrowCursor);
            QCOMPARE(canvas->grab(), still);
            QTest::mouseRelease(canvas, Qt::LeftButton, Qt::NoModifier, from + QPoint(40, 30));
        }
        QVERIFY(unchanged());
        QVERIFY2(window.statusBar()->currentMessage().isEmpty(),
                 qPrintable(window.statusBar()->currentMessage()));
        QCOMPARE(doc.selections(), QStringList({"reading", "warning"}));

        canvas->setFocus();
        QTRY_VERIFY(canvas->hasFocus());
        window.statusBar()->clearMessage();
        QTest::keyClick(canvas, Qt::Key_Right);
        QCOMPARE(window.statusBar()->currentMessage(), notice);
        QTest::keyClick(canvas, Qt::Key_Delete);
        for (auto key : {Qt::Key_C, Qt::Key_V, Qt::Key_D, Qt::Key_Z})
            QTest::keyClick(canvas, key, Qt::ControlModifier);
        QVERIFY(unchanged());
        // An action that is off does nothing when it is triggered.
        undo->trigger();
        settings->trigger();
        manageTargets->click();
        manageData->click();
        QVERIFY(unchanged());

        QVERIFY(!drop({16, 32}));
        {
            // Not taken when it enters: the pointer shows that nothing can be dropped.
            QMimeData mime;
            mime.setData(Canvas::controlMime, "label");
            QDragEnterEvent enter(canvas->fromDevice({16, 32}), Qt::CopyAction, &mime, Qt::LeftButton,
                                  Qt::NoModifier);
            enter.accept();
            QApplication::sendEvent(canvas, &enter);
            QVERIFY(!enter.isAccepted());
        }
        library->setCurrentRow(0);
        emit library->itemActivated(library->item(0));
        QTRY_VERIFY(layers->isVisible());
        lockSecondLayer();
        QVERIFY(unchanged());
        // The simulation settings are not kept in a project that is only viewed.
        window.statusBar()->clearMessage();
        keep->click();
        QVERIFY(unchanged());
        QCOMPARE(window.statusBar()->currentMessage(), notice);
        QVERIFY2(opened.isEmpty(), qPrintable(opened.join(", ")));

        pick(selector, QString());
        QVERIFY(!doc.readOnly() && unchanged());
        QVERIFY(pane->isEnabled() && pageSettings->isEnabled() && configuration->widget()->isEnabled());
        QVERIFY(library->isEnabled() && components->isEnabled());
        QVERIFY(manageTargets->isEnabled() && manageData->isEnabled());
        QVERIFY(settings->isEnabled() && undo->isEnabled() && !redo->isEnabled());
        for (auto menu : menus)
            QVERIFY2(menu->isEnabled() && menu->menuAction()->isEnabled(), qPrintable(menu->title()));
        for (auto button : tools)
            QVERIFY2(button->isEnabled(), qPrintable(button->accessibleName()));

        // The same gestures edit the project.
        QCOMPARE(doc.selections(), QStringList({"reading", "warning"}));
        drag("warning");
        QCOMPARE(doc.undo.count(), 2);
        QCOMPARE(doc.widgetById("reading")["x"].toInt(), 30);
        QCOMPARE(doc.widgetById("warning")["y"].toInt(), 110);
        QTest::keyClick(canvas, Qt::Key_Right);
        QCOMPARE(doc.undo.count(), 3);
        QCOMPARE(doc.widgetById("reading")["x"].toInt(), 31);
        QVERIFY(drop({16, 32}));
        QCOMPARE(doc.undo.count(), 4);
        QCOMPARE(doc.selectedWidget()["type"].toString(), QString("label"));
        lockSecondLayer();
        QCOMPARE(doc.undo.count(), 5);
        canvas->setFocus();
        QTRY_VERIFY(canvas->hasFocus());
        QTest::keyClick(canvas, Qt::Key_Z, Qt::ControlModifier);
        QCOMPARE(doc.undo.index(), 4);
        QVERIFY(redo->isEnabled());
        QVERIFY2(opened.isEmpty(), qPrintable(opened.join(", ")));
    }

    void windowSavesAndOpensTheProject() {
        QTemporaryDir dir;
        QVERIFY(dir.isValid());
        const auto file = dir.filePath("带目标.lvgs");
        QString error;
        {
            Document source;
            QVERIFY2(source.load(design(), &error), qPrintable(error));
            QVERIFY2(source.save(file, &error), qPrintable(error));
        }
        Window window;
        window.show();
        auto &doc = window.doc;
        auto selector = window.findChild<QComboBox *>("viewTarget");
        auto notice = window.findChild<QLabel *>("viewTargetStatus");
        auto save = actionNamed(window, "保存");
        QVERIFY(selector && notice && save);
        QVERIFY(window.openPath(file));
        QVERIFY(doc.select("title") && doc.changeWidget({{"text", "客厅"}}));
        const auto project = doc.project();
        pick(selector, "small");
        QVERIFY(doc.readOnly() && doc.dirty());
        QVERIFY(window.windowTitle().startsWith("* "));
        QVERIFY(save->isEnabled());
        save->trigger();
        QVERIFY(!doc.dirty());
        QVERIFY(!window.windowTitle().startsWith("* "));
        QCOMPARE(doc.viewTarget(), QString("small"));
        QJsonObject written;
        QVERIFY2(readProjectFile(file, written, &error), qPrintable(error));
        QCOMPARE(written, project);
        QCOMPARE(written["width"].toInt(), 320);
        // A project that is opened is shown as itself.
        QVERIFY(window.openPath(file));
        QVERIFY(doc.viewTarget().isEmpty() && !doc.readOnly());
        QCOMPARE(selector->currentIndex(), 0);
        QVERIFY(notice->isHidden());
        QCOMPARE(doc.project(), project);
    }

    void estimatesAreThoseOfTheTarget() {
        Window window;
        window.show();
        auto &doc = window.doc;
        QVERIFY(doc.load(design()));
        auto selector = window.findChild<QComboBox *>("viewTarget");
        auto dock = window.findChild<ResourcePanel *>("resourceAnalysis");
        QVERIFY(selector && dock);
        auto monitor = dock->findChild<ResourceMonitor *>();
        auto tabs = dock->findChild<QTabBar *>("resourceTabs");
        auto details = dock->findChild<QTextBrowser *>("usageDetails");
        auto configure = dock->findChild<QToolButton *>("resourceConfigure");
        QVERIFY(monitor && tabs && details && configure);
        // The page with the display buffer and the depth it is estimated at.
        dock->show();
        dock->raise();
        tabs->setCurrentIndex(5);
        const auto settled = [&] {
            return !monitor->pending() && monitor->result().revision == doc.revision();
        };
        QTRY_VERIFY_WITH_TIMEOUT(settled(), 30000);
        const auto own = monitor->result();
        QVERIFY2(own.flash.error.isEmpty(), qPrintable(own.flash.error));
        QCOMPARE(own.ram.device.display, qint64(320 * 240 * 2));

        for (const auto name : {"small", "legacy"}) {
            pick(selector, name);
            QVERIFY2(monitor->pending(), name);
            QTRY_VERIFY_WITH_TIMEOUT(settled(), 30000);
            const auto viewed = monitor->result();
            QVERIFY2(viewed.flash.error.isEmpty(), qPrintable(viewed.flash.error));
            // A project of its own with the settings of the target.
            Document alone;
            QVERIFY2(alone.load(targetProject(doc.project(), name)), name);
            ResourceMonitor reference(alone, nullptr);
            reference.setSettings(monitor->settings());
            QTRY_VERIFY_WITH_TIMEOUT(!reference.pending(), 30000);
            const auto &expected = reference.result();
            QVERIFY2(expected.flash.error.isEmpty(), qPrintable(expected.flash.error));
            QCOMPARE(viewed.version, alone.version());
            QCOMPARE(viewed.flash.total(), expected.flash.total());
            QCOMPARE(viewed.flash.fonts, expected.flash.fonts);
            QCOMPARE(viewed.flash.images, expected.flash.images);
            QCOMPARE(viewed.flash.metadata, expected.flash.metadata);
            QCOMPARE(viewed.flash.code, expected.flash.code);
            QCOMPARE(viewed.ram.total(), expected.ram.total());
            QCOMPARE(viewed.ram.peak, expected.ram.peak);
            QCOMPARE(viewed.ram.device.total(), expected.ram.device.total());
            QCOMPARE(viewed.ram.devicePeak.total(), expected.ram.devicePeak.total());
            QCOMPARE(viewed.rows.size(), expected.rows.size());
            // And not those of the project: another screen, other fonts, other pixels.
            const auto screen = alone.size();
            QCOMPARE(viewed.ram.device.display, qint64(screen.width() * screen.height() * 2));
            QVERIFY2(viewed.flash.fonts != own.flash.fonts && viewed.flash.images != own.flash.images, name);
            // The depth is the device setting of this computer, 16 bits. A
            // target that says something else of its display is told apart.
            const auto text = details->toPlainText();
            const QString note("导出目标 small 填写的屏幕色深是 32 位。显示缓冲按“设备参数”里的 16 位估算");
            QVERIFY2(text.contains(QString("%1 × %2 · 16 位").arg(screen.width()).arg(screen.height())),
                     qPrintable(text));
            QVERIFY2(text.contains("填写的屏幕色深") == (QString(name) == "small"), qPrintable(text));
            if (QString(name) == "small")
                QVERIFY2(text.contains(note), qPrintable(text));
            // The device settings name what they are about.
            configure->click();
            QPointer<QDialog> dialog = dock->findChild<QDialog *>("resourceDeviceDialog");
            QVERIFY(dialog);
            bool named = false;
            for (auto label : dialog->findChildren<QLabel *>())
                named = named || label->text().startsWith(QString("导出目标 %1  %2 × %3")
                                                              .arg(QString(name))
                                                              .arg(screen.width())
                                                              .arg(screen.height()));
            QVERIFY2(named, name);
            dialog->reject();
            QTRY_VERIFY(dialog.isNull());
            QTRY_VERIFY_WITH_TIMEOUT(settled(), 30000);
        }
        QCOMPARE(monitor->result().version, QString("8.4.0"));

        pick(selector, QString());
        QTRY_VERIFY_WITH_TIMEOUT(settled(), 30000);
        QCOMPARE(monitor->result().version, QString("9.5.0"));
        QCOMPARE(monitor->result().flash.total(), own.flash.total());
        QCOMPARE(monitor->result().ram.devicePeak.total(), own.ram.devicePeak.total());
        QVERIFY2(details->toPlainText().contains("320 × 240 · 16 位") &&
                     !details->toPlainText().contains("填写的屏幕色深"),
                 qPrintable(details->toPlainText()));
    }

    // What is compiled on this computer is the target that is viewed. What is
    // exported is every target, whatever is viewed.
    void hostBuildsUseTheTargetAndExportIsComplete() {
        QTemporaryDir dir;
        QVERIFY(dir.isValid());
        Window window;
        window.show();
        auto &doc = window.doc;
        QVERIFY(doc.load(design()));
        const auto project = doc.project();
        auto selector = window.findChild<QComboBox *>("viewTarget");
        auto check = window.findChild<QLabel *>("verificationStatus");
        auto measured = window.findChild<QLabel *>("measuredSize");
        auto verify = actionNamed(window, "逐页核对");
        auto simulate = window.findChild<QAction *>("openSimulator");
        auto exporting = window.findChild<QAction *>("exportFirmware");
        QVERIFY(selector && check && measured && verify && simulate && exporting);
        const QString running("验证进行中");
        const auto verified = [&](const QString &expected) {
            verify->trigger();
            QCOMPARE(check->text(), running);
            QTRY_VERIFY_WITH_TIMEOUT(check->text() != running, 150000);
            QVERIFY2(check->text() == QString("各页首帧一致"),
                     qPrintable(check->text() + " " + check->toolTip()));
            QCOMPARE(check->toolTip(), expected);
        };

        // The result says what was verified: the export writes the targets,
        // and this is the project itself, two pages of 320 × 240.
        verified("工程本身：LVGL 9.5.0 全部 2 页首帧一致，已核对 153600 个像素。");
        if (QTest::currentTestFailed())
            return;
        // A change of the project ends it, and stays the reason when the view
        // changes after it.
        const QString changed("工程或模拟输入已改变，请重新验证。");
        QVERIFY(doc.select("title") && doc.changeWidget({{"text", "客厅"}}));
        QCOMPARE(check->text(), QString("验证已过期"));
        QCOMPARE(check->toolTip(), changed);
        QTRY_COMPARE(measured->text(), QString("工程已变更，请重新核对"));
        doc.undo.undo();
        QVERIFY(!doc.dirty());
        pick(selector, "small");
        QCOMPARE(check->toolTip(), changed);
        QTRY_COMPARE(measured->text(), QString("工程已变更，请重新核对"));

        // 32-bit on its board, verified here at 16: two pages of 240 × 160.
        verified("导出目标 small：LVGL 9.5.0 全部 2 页首帧一致，已核对 76800 个像素。");
        if (QTest::currentTestFailed())
            return;
        // The result of one view does not stand for another. Nothing in the
        // project changed, and nothing says that it did.
        pick(selector, "legacy");
        QCOMPARE(check->text(), QString("验证已过期"));
        QCOMPARE(check->toolTip(), QString("查看的对象已切换，请重新验证。"));
        QTRY_COMPARE(measured->text(), QString("查看的对象已切换，请重新核对"));
        // LVGL 8 with swapped bytes on its board: two pages of 200 × 150.
        verified("导出目标 legacy：LVGL 8.4.0 全部 2 页首帧一致，已核对 60000 个像素。");
        if (QTest::currentTestFailed())
            return;

#ifdef Q_OS_WIN
        // The simulator links the pixels of its images with an assembler
        // directive of Windows object files, so this design builds there only.
        simulate->trigger();
        auto simulator = window.findChild<SimulatorWindow *>();
        QVERIFY(simulator);
        QString failure;
        connect(simulator, &SimulatorWindow::error, &window, [&](const QString &what) { failure = what; });
        QVERIFY(simulator->windowTitle().contains("LVGL 8.4.0") &&
                simulator->windowTitle().contains("200 × 150"));
        QTRY_VERIFY_WITH_TIMEOUT(simulator->ready() || !simulator->matches(doc), 240000);
        QVERIFY2(simulator->ready() && failure.isEmpty(), qPrintable(failure));
        QCOMPARE(simulator->image().size(), QSize(200, 150));
        QCOMPARE(simulator->pageId(), QString("home"));
#endif

        // Exported from this view: both targets, as from the project itself.
        const auto out = dir.filePath("out"), reference = dir.filePath("reference");
        QVERIFY(QMetaObject::invokeMethod(&window, "startExport", Q_ARG(QString, out)));
        QString refused;
        QTimer watch;
        connect(&watch, &QTimer::timeout, &window, [&] {
            if (auto dialog = qobject_cast<QDialog *>(QApplication::activeModalWidget())) {
                refused = dialog->windowTitle();
                dialog->reject();
            }
        });
        watch.start(20);
        QTRY_VERIFY_WITH_TIMEOUT(exporting->isEnabled(), 60000);
        QVERIFY2(refused.isEmpty(), qPrintable(refused));
        QVERIFY(window.statusBar()->currentMessage().startsWith("生成完成："));
        QString error;
        QVERIFY2(exportTargets(project, reference, &error), qPrintable(error));
        for (const auto name : {"small", "legacy"}) {
            const auto files = tree(out + "/" + name + "/firmware");
            QVERIFY2(files.contains("studio_ui.h") && files.contains("ui_sources.txt"), name);
            QVERIFY2(files == tree(reference + "/" + name + "/firmware"), name);
        }
        QVERIFY(!QFileInfo::exists(out + "/firmware"));
        QCOMPARE(doc.viewTarget(), QString("legacy"));
        QCOMPARE(doc.project(), project);
        QVERIFY(!doc.dirty());

#ifdef Q_OS_WIN
        // The simulator of one view is not that of another.
        QVERIFY(simulator->matches(doc));
        pick(selector, QString());
        QVERIFY(!simulator->matches(doc));
        simulator->close();
#endif
    }
};
QTEST_MAIN(TargetViewTests)
#include "target_view_tests.moc"
