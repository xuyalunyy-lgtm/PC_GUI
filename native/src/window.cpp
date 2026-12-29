#include "window.h"
#include "appearance.h"
#include "resource_panel.h"
#include <QTabBar>
#include <QShortcut>
#include "simulator.h"
#include "exporter.h"
#include "catalog.h"
#include "scene.h"
#include <QApplication>
#include <QCloseEvent>
#include <QDockWidget>
#include <QDialogButtonBox>
#include <QFileDialog>
#include <QHeaderView>
#include <QMenuBar>
#include <QPainter>
#include <QMessageBox>
#include <QPushButton>
#include <QScreen>
#include <QScrollBar>
#include <QSplitter>
#include <QSettings>
#include <QStatusBar>
#include <QTabWidget>
#include <QTime>
#include <QToolBar>
#include <QVBoxLayout>
#include <QRegularExpressionValidator>
#include <QScopedValueRollback>

namespace studio {
namespace {
class Workspace final : public QScrollArea {
    QPixmap tile{20,20};
    bool lastDark=false,initialized=false;
protected:
    void paintEvent(QPaintEvent *) override {
        const bool dark=palette().window().color().lightness()<128;
        if(!initialized||lastDark!=dark){
            initialized=true;lastDark=dark;
            tile.fill(QColor(dark?"#121620":"#e9eef5"));
            QPainter p(&tile);p.setPen(QColor(dark?"#303c50":"#c6d3e2"));p.drawPoint(10,10);
        }
        QPainter p(viewport());p.drawTiledPixmap(viewport()->rect(),tile);
    }
};
QDockWidget *dock(QMainWindow *w, const char *id,const QString &title,
                  Qt::DockWidgetArea area,QWidget *content) {
    auto *d=new QDockWidget(title,w); d->setObjectName(id);
    d->setWidget(content);w->addDockWidget(area,d);return d;
}
QPushButton *button(const QString &text,QLayout *layout) {
    auto b=new QPushButton(text);layout->addWidget(b);return b;
}
QComboBox *choices(std::initializer_list<QPair<QString,QString>> values) {
    auto c=new QComboBox;
    for(auto i:values)c->addItem(i.first,i.second);
    return c;
}
QComboBox *sources(){
    return choices({{"未绑定",""},{"高温告警","alarm"},{"门开告警","door"}});
}
QComboBox *actionsList(){
    return choices({{"无动作",""},{"进入页面","push"},{"返回上页","back"},{"请求确认告警","confirm"}});
}
QSpinBox *integer(int low,int high) {
    auto input=new QSpinBox;input->setRange(low,high);input->setKeyboardTracking(false);return input;
}
void choose(QComboBox *combo,const QString &value){combo->setCurrentIndex(combo->findData(value));}
}

Window::Window(QWidget *parent,bool definitionEditor)
    :QMainWindow(parent),preview(doc,QApplication::applicationDirPath()),editingDefinition(definitionEditor){
    if(editingDefinition)setWindowFlags(Qt::Widget);
    setObjectName("LVGLStudio");
    resize(1260,820);setMinimumSize(820,560);
    setDockOptions(AllowTabbedDocks|AllowNestedDocks);
    applyAppearance(this);
    viewport=new Workspace;viewport->setObjectName("workspace");viewport->setAlignment(Qt::AlignCenter);
    canvas=new Canvas(doc,preview);viewport->setWidget(canvas);setCentralWidget(viewport);
    canvas->setAutoFillBackground(false);
    setupNavigation();setupProperties();setupAdvanced();setupData();setupToolbar();
    setupStructureTools();
    checkLabel=new QLabel("尚未核对首帧");checkLabel->setObjectName("verificationStatus");
    statusBar()->addPermanentWidget(checkLabel);
    connect(&verifier,&Verifier::progress,this,[this](const QString &msg){
        statusBar()->showMessage(msg);checkLabel->setToolTip(msg);
    });
    connect(&verifier,&Verifier::completed,this,[this](bool success,const QString &msg){
        verifyAction->setText("逐页核对");
        checked=success&&!stale;
        checkResult=stale?QString("工程或模拟输入已改变，本次验证已过期。"):msg;
        checkLabel->setText(stale?"核对已过期":checked?"各页首帧一致":msg.contains("已取消")?"已取消核对":"核对失败");
        checkLabel->setToolTip(checkResult);status(checkResult.left(120));
    });
    connect(&doc,&Document::contentChanged,this,&Window::expireVerification);
    connect(&doc,&Document::sampleChanged,this,&Window::expireVerification);
    stateLabel=new QLabel;frameLabel=new QLabel;
    statusBar()->addPermanentWidget(stateLabel);statusBar()->addPermanentWidget(frameLabel);
    auto view=menuBar()->addMenu("视图");
    addAppearanceMenu(view,this);
    view->addSeparator();
    if(editingDefinition)view->menuAction()->setVisible(false);
    for(auto d:{left,right,advanced,live})view->addAction(d->toggleViewAction());
    if(!editingDefinition){
        auto analysis=new ResourcePanel(doc,verifyAction,this);
        resources=analysis;
        view->addAction(resources->toggleViewAction());
        connect(&verifier,&Verifier::compiledSize,analysis,&ResourcePanel::setCompiled);
        connect(analysis,&ResourcePanel::locate,this,[this](const QString &page,const QString &id){
            if(doc.mode()==Document::Running)doc.pause();
            if(!doc.switchPage(page))return;
            pageFilter->clear();
            left->findChild<QTabWidget*>("navigatorTabs")->setCurrentIndex(0);
            if(!doc.select(id)||id.isEmpty())return;
            const auto w=doc.selectedWidget();
            const auto center=canvas->fromDevice({w["x"].toInt()+w["w"].toInt()/2,w["y"].toInt()+w["h"].toInt()/2});
            viewport->ensureVisible(center.x(),center.y());
            if(!w["canvasVisible"].toBool())status("已定位图层，该控件在画布中隐藏。");
        });
    }
    view->addAction("召回实时数据窗口",this,[this]{live->setFloating(false);addDockWidget(Qt::BottomDockWidgetArea,live);live->show();live->raise();});
    view->addAction("重启预览进程",&preview,&Preview::restart);
    auto alignment=menuBar()->addMenu("对齐");
    const QPair<QString,Qt::AlignmentFlag> edges[]={{"左对齐",Qt::AlignLeft},{"水平居中",Qt::AlignHCenter},
        {"右对齐",Qt::AlignRight},{"顶部对齐",Qt::AlignTop},{"垂直居中",Qt::AlignVCenter},{"底部对齐",Qt::AlignBottom}};
    for(const auto &edge:edges)alignment->addAction(edge.first,this,[this,edge]{
        if(doc.selections().size()<2)status("按住 Ctrl 多选控件，以最后选中的控件为基准对齐。");
        else doc.alignSelection(edge.second);
    });
    connect(&doc,&Document::resetView,this,&Window::refreshAll);
    connect(&doc,&Document::selectionChanged,this,&Window::refreshSelection);
    connect(&doc,&Document::zoomChanged,this,[this]{QSignalBlocker guard(zoom);zoom->setValue(doc.zoom());});
    connect(&doc,&Document::modeChanged,this,&Window::refreshMode);
    connect(&doc,&Document::sampleChanged,this,&Window::displaySample);
    connect(&doc,&Document::confirmationRequested,this,[this]{
        confirmation->setProperty("waiting",true);
        confirmations.append("confirm"); confirmation->setText(QString("收到确认请求 × %1，等待设备回执").arg(confirmations.size()));
        updateMonitor();status(confirmation->text());
    });
    connect(&doc,&Document::message,this,&Window::status);
    connect(&doc.undo,&QUndoStack::indexChanged,this,&Window::refreshTitle);
    connect(&preview,&Preview::updated,this,[this]{
        const QString prefix="LVGL "+doc.version()+"  ·  ";
        const auto detail=preview.status();
        frameLabel->setText(detail.startsWith(prefix)?detail.mid(prefix.size()):detail);
        if(!videoProgress->isHidden()&&preview.ready()){
            const auto position=preview.frameContext().value("videoMs").toInt(-1);
            if(position>=0)videoProgress->setValue(position);
        }
    });
    connect(&preview,&Preview::fault,this,&Window::status);
    if(editingDefinition){
        setContextMenuPolicy(Qt::NoContextMenu);
        for(auto d:{left,right,advanced,live})d->setFeatures(QDockWidget::NoDockWidgetFeatures);
        advanced->setFeatures(QDockWidget::DockWidgetClosable);
        checkLabel->hide();
        resizeDocks({left,right},{205,296},Qt::Horizontal);
    }else restoreLayout();
    loadSamples();refreshAll();refreshMode();displaySample();
    doc.setZoom(175);doc.select("warning");preview.refresh();
}
void Window::setupToolbar(){
    auto bar=addToolBar("项目");bar->setMovable(false);bar->setObjectName("projectToolbar");
    bar->setIconSize({18,18});bar->setToolButtonStyle(Qt::ToolButtonTextBesideIcon);
    auto fileMenu=menuBar()->addMenu("工程");
    auto tool=[fileMenu](QString name,const QKeySequence &key,auto callback){
        return fileMenu->addAction(name,key,fileMenu,callback);
    };
    auto show=[bar](QAction *a,Glyph shape,bool iconOnly=false){
        a->setProperty("glyph",int(shape));a->setIcon(glyph(shape));bar->addAction(a);
        if(iconOnly)qobject_cast<QToolButton*>(bar->widgetForAction(a))->setToolButtonStyle(Qt::ToolButtonIconOnly);
    };
    auto mark=new QLabel;mark->setPixmap(glyph(Glyph::Brand).pixmap(23,23));bar->addWidget(mark);
    auto brand=new QLabel("LVGL GUI");brand->setObjectName("brand");bar->addWidget(brand);
    activePage=new QLabel;activePage->setObjectName("activePage");activePage->setTextFormat(Qt::PlainText);
    activePage->setMaximumWidth(190);bar->addWidget(activePage);
    bar->addSeparator();
    designActions.append(tool("新建",QKeySequence::New,[this]{replaceDesign(blankProject(),175);}));
    designActions.append(tool("打开…",QKeySequence::Open,[this]{
        auto path=QFileDialog::getOpenFileName(this,"打开原生工程",{},"界面工程 (*.lvgs *.json)");
        if(!path.isEmpty())openPath(path);
    }));
    show(tool("保存",QKeySequence::Save,[this]{save(false);}),Glyph::Save,true);
    fileMenu->addAction("另存为…",QKeySequence::SaveAs,this,[this]{save(true);});
    fileMenu->addSeparator();
    designActions.append(tool("国漫影集",{},[this]{openAlbum(false);}));
    designActions.append(tool("控件示例",{},[this]{replaceDesign(galleryProject(),100);}));
    designActions.append(fileMenu->addAction("温控器示例",this,[this]{replaceDesign(exampleProject(),175);}));
    designActions.append(fileMenu->addAction("从素材目录创建四级影集…",this,[this]{openAlbum(true);}));
    fileMenu->addSeparator();
    undoAction=new QAction("撤销",this);redoAction=new QAction("重做",this);
    connect(undoAction,&QAction::triggered,&doc.undo,&QUndoStack::undo);
    connect(redoAction,&QAction::triggered,&doc.undo,&QUndoStack::redo);
    undoAction->setShortcut(QKeySequence::Undo);redoAction->setShortcut(QKeySequence::Redo);
    show(undoAction,Glyph::Undo,true);show(redoAction,Glyph::Redo,true);
    bar->addSeparator();
    version=new QComboBox;version->setObjectName("lvglVersion");version->addItems({"8.4.0","9.5.0"});
    version->setToolTip("固件与预览使用的 LVGL 版本");
    statusBar()->addPermanentWidget(new QLabel("  LVGL "));statusBar()->addPermanentWidget(version);
    connect(version,&QComboBox::currentTextChanged,this,[this](QString v){
        if(!updating)doc.changeProject({{"lvgl",v}});
    });
    zoom=integer(10,600);zoom->setValue(100);zoom->setSuffix("%");zoom->setSingleStep(25);
    zoom->setToolTip("画布缩放");bar->addWidget(zoom);
    connect(zoom,&QSpinBox::valueChanged,&doc,&Document::setZoom);
    auto fit=new QAction("适应画布",this);show(fit,Glyph::Fit,true);
    connect(fit,&QAction::triggered,this,[this]{
        auto s=viewport->viewport()->size()-QSize(44,44);
        doc.setZoom(qMin(s.width()*100/doc.size().width(),s.height()*100/doc.size().height()));
    });
    auto stretch=new QWidget;stretch->setSizePolicy(QSizePolicy::Expanding,QSizePolicy::Preferred);
    bar->addWidget(stretch);
    auto dataAction=tool("实时数据",QKeySequence("Ctrl+D"),[this]{
        live->setVisible(!live->isVisible());if(live->isVisible())live->raise();
    });
    show(dataAction,Glyph::Data,true);
    runAction=tool("试运行",QKeySequence(Qt::Key_F5),[this]{simulation();});
    stopAction=tool("停止",QKeySequence("Shift+F5"),[this]{stopSimulation(false);});
    stayAction=tool("留在本页",{},[this]{stopSimulation(true);});
    stayAction->setToolTip("结束仿真并继续编辑当前页面");
    show(stopAction,Glyph::Stop,true);bar->addAction(stayAction);
    show(runAction,Glyph::Play);bar->widgetForAction(runAction)->setObjectName("run");
    auto simulate=tool("独立模拟器",QKeySequence("Ctrl+F5"),[this]{
        if(simulator&&!simulator->matches(doc)){simulator->close();simulator=nullptr;}
        if(!simulator){
            simulator=new SimulatorWindow(doc,this);
            simulator->setAttribute(Qt::WA_DeleteOnClose);
            connect(simulator,&SimulatorWindow::error,this,[this](const QString &why){status(why.section('\n',0,0));});
            simulator->show();simulator->start();
        }else if(simulator->isMinimized())simulator->showNormal();
        simulator->raise();simulator->activateWindow();
    });
    simulate->setObjectName("openSimulator");show(simulate,Glyph::Display);
    bar->widgetForAction(simulate)->setObjectName("openSimulator");
    simulate->setToolTip("编译当前工程的固件代码，在独立窗口中操作真实 LVGL 界面（Ctrl+F5）");
    fileMenu->addSeparator();
    verifyAction=tool("逐页核对",QKeySequence("Ctrl+Shift+F5"),[this]{
        if(verifier.busy()){verifier.cancel();return;}
        checked=false;stale=false;checkResult="验证进行中";
        checkLabel->setText(checkResult);verifyAction->setText("取消验证");verifier.start(doc);
    });
    verifyAction->setToolTip("后台比对生成代码与画布上每一页的首帧（Ctrl+Shift+F5）");
    exportAction=tool("导出 C",QKeySequence("Ctrl+E"),[this]{exportFiles();});
    exportAction->setObjectName("exportFirmware");
    auto results=fileMenu->addAction("查看验证结果",this,[this]{QMessageBox::information(this,"独立原生验证",checkResult);});
    auto output=new QToolButton;output->setText("导出");output->setPopupMode(QToolButton::InstantPopup);
    auto exportMenu=new QMenu(output);output->setMenu(exportMenu);
    exportMenu->addAction(verifyAction);exportMenu->addAction(results);exportMenu->addSeparator();exportMenu->addAction(exportAction);
    bar->addWidget(output);
    if(editingDefinition){
        fileMenu->menuAction()->setVisible(false);
        for(auto a:fileMenu->actions()){a->setShortcut({});a->setVisible(false);}
        for(auto a:bar->actions()){
            if(a==undoAction||a==redoAction||a->text()=="适应画布"||bar->widgetForAction(a)==zoom)continue;
            a->setShortcut({});a->setVisible(false);
        }
        bar->addAction("顺序前移",this,[this]{doc.reorder(-1);});
        bar->addAction("顺序后移",this,[this]{doc.reorder(1);});
    }
}

void Window::setupNavigation(){
    auto panel=new QWidget;auto layout=new QVBoxLayout(panel);layout->setContentsMargins(9,4,9,8);
    auto tabs=new QTabWidget;layout->addWidget(tabs);
    auto project=new QWidget;auto list=new QVBoxLayout(project);list->setContentsMargins(0,6,0,0);
    auto splitter=new QSplitter(Qt::Vertical);list->addWidget(splitter,1);splitter->setChildrenCollapsible(false);
    auto pagePanel=new QWidget;auto pgLayout=new QVBoxLayout(pagePanel);pgLayout->setContentsMargins(0,0,0,0);
    splitter->addWidget(pagePanel);pagePanel->setVisible(!editingDefinition);
    auto control=[](QHBoxLayout *row,Glyph shape,const QString &title){
        auto button=new QToolButton;button->setProperty("compact",true);
        auto action=new QAction(glyph(shape),title,button);action->setProperty("glyph",int(shape));
        button->setDefaultAction(action);button->setAccessibleName(title);
        row->addWidget(button);return button;
    };
    pageTools=new QWidget;auto tools=new QHBoxLayout(pageTools);tools->setContentsMargins(0,0,0,0);
    pgLayout->addWidget(pageTools);
    pageFilter=new QLineEdit;pageFilter->setPlaceholderText("搜索页面");pageFilter->setClearButtonEnabled(true);
    pageFilter->setObjectName("pageFilter");tools->addWidget(pageFilter,1);
    connect(pageFilter,&QLineEdit::textChanged,this,&Window::filterPages);
    connect(control(tools,Glyph::Plus,"添加页面"),&QToolButton::clicked,this,[this]{pageFilter->clear();doc.addPage();});
    auto more=control(tools,Glyph::More,"页面操作");
    auto menu=new QMenu(more);more->setMenu(menu);more->setPopupMode(QToolButton::InstantPopup);
    menu->addAction("页面与屏幕设置…",this,&Window::configurePage);
    menu->addAction("删除当前页",this,[this]{
        if(QMessageBox::question(this,"删除页","删除当前页面并移除指向它的跳转？")==QMessageBox::Yes)doc.removePage();
    });
    pages=new QListWidget;pages->setObjectName("pages");pgLayout->addWidget(pages,1);
    pages->setHorizontalScrollBarPolicy(Qt::ScrollBarAlwaysOff);
    links=new QListWidget;links->setObjectName("simulationLinks");pgLayout->addWidget(links,1);
    links->setHorizontalScrollBarPolicy(Qt::ScrollBarAlwaysOff);
    links->setCursor(Qt::PointingHandCursor);
    auto follow=[this](QListWidgetItem *item){
        if(!item||doc.mode()!=Document::Running)return;
        const auto id=item->data(Qt::UserRole).toString(),page=doc.pageId();
        // Page changes repopulate the list. Let the view finish handling the
        // current mouse event before dropping its items.
        QTimer::singleShot(0,this,[this,id,page]{if(doc.pageId()==page)doc.click(id);});
    };
    connect(links,&QListWidget::itemClicked,this,follow);
    for(auto key:{Qt::Key_Return,Qt::Key_Enter}){
        auto shortcut=new QShortcut(QKeySequence(key),links);shortcut->setContext(Qt::WidgetShortcut);
        connect(shortcut,&QShortcut::activated,this,[this,follow]{follow(links->currentItem());});
    }
    layerPanel=new QWidget;auto layerLayout=new QVBoxLayout(layerPanel);layerLayout->setContentsMargins(0,5,0,0);
    splitter->addWidget(layerPanel);
    auto layerBar=new QHBoxLayout;layerLayout->addLayout(layerBar);
    auto heading=new QLabel("图层");heading->setProperty("caption",true);layerBar->addWidget(heading,1);
    connect(control(layerBar,Glyph::Trash,"删除选中控件"),&QToolButton::clicked,&doc,&Document::removeWidget);
    layers=new QListWidget;layers->setObjectName("layers");layerLayout->addWidget(layers,1);
    splitter->setSizes({260,245});
    tabs->addTab(project,editingDefinition?"图层":"页面");
    setupLibrary(tabs);
    historyDepth=new QWidget;auto options=new QHBoxLayout(historyDepth);options->setContentsMargins(4,0,4,0);
    options->addWidget(new QLabel("保留父页层数"),1);
    depth=integer(0,16);options->addWidget(depth);list->addWidget(historyDepth);historyDepth->setVisible(!editingDefinition);
    connect(depth,&QSpinBox::valueChanged,this,[this](int n){if(!updating)doc.changeProject({{"keepParents",n}});});
    connect(pages,&QListWidget::currentRowChanged,this,[this](int row){
        if(!updating&&row>=0&&doc.mode()!=Document::Running)doc.switchPage(pages->item(row)->data(Qt::UserRole).toString());
    });
    layers->setSelectionMode(QAbstractItemView::ExtendedSelection);
    connect(layers,&QListWidget::itemSelectionChanged,this,[this]{
        if(updating)return;
        QStringList ids;
        for(auto item:layers->selectedItems())if(item!=layers->currentItem())ids<<item->data(Qt::UserRole).toString();
        if(auto item=layers->currentItem();item&&item->isSelected())ids<<item->data(Qt::UserRole).toString();
        doc.selectMany(ids);
    });
    left=dock(this,"navigator","工程",Qt::LeftDockWidgetArea,panel);
    left->setMinimumWidth(184);
}
void Window::filterPages(){
    const auto term=doc.mode()==Document::Running?QString():pageFilter->text().trimmed();
    for(int i=0;i<pages->count();++i){
        auto item=pages->item(i);
        item->setHidden(!item->text().contains(term,Qt::CaseInsensitive));
    }
}
void Window::updateLinks(){
    // Follow the same visible navigation buttons as the canvas, so links
    // respect the current page stack and do not bypass bindings.
    if(doc.mode()!=Document::Running)return;
    links->clear();
    QHash<QString,QString> names;
    for(const auto &item:doc.project()["pages"].toArray()){
        const auto page=item.toObject();
        names.insert(page["id"].toString(),page["name"].toString().trimmed());
    }
    for(const auto &item:doc.widgets()){
        auto widget=item.toObject();
        const bool back=widget["action"]=="back";
        if((back?doc.stackDepth()<2:widget["action"]!="push")||!doc.isVisible(widget))continue;
        const auto label=back?QString("返回上页"):names.value(widget["target"].toString());
        auto link=new QListWidgetItem(glyph(back?Glyph::Undo:Glyph::Page),label,links);
        link->setData(Qt::UserRole,widget["id"].toString());link->setToolTip(label);
    }
    if(!links->count()){
        auto empty=new QListWidgetItem("当前页没有跳转",links);
        empty->setFlags(Qt::NoItemFlags);
    }
}
void Window::configurePage(){
    QDialog dialog(this);dialog.setWindowTitle("页面与屏幕设置");
    auto form=new QFormLayout(&dialog);
    auto name=new QLineEdit(doc.page()["name"].toString());
    auto bg=new QLineEdit(doc.page()["bg"].toString());
    auto initial=new QCheckBox("设为固件起始页");
    initial->setChecked(doc.pageId()==doc.project()["initialPage"].toString());
    initial->setEnabled(!initial->isChecked());
    auto width=integer(1,2048),height=integer(1,2048);
    width->setValue(doc.size().width());height->setValue(doc.size().height());
    form->addRow("页面名称",name);form->addRow("背景色",bg);form->addRow(initial);
    form->addRow("所有页面宽度",width);form->addRow("所有页面高度",height);
    auto buttons=new QDialogButtonBox;
    buttons->addButton("应用",QDialogButtonBox::AcceptRole);buttons->addButton("取消",QDialogButtonBox::RejectRole);
    form->addRow(buttons);
    connect(buttons,&QDialogButtonBox::rejected,&dialog,&QDialog::reject);
    connect(buttons,&QDialogButtonBox::accepted,&dialog,[&]{
        if(name->text().trimmed().isEmpty()||!QRegularExpression("^#[0-9a-fA-F]{6}$").match(bg->text()).hasMatch()){
            QMessageBox::warning(&dialog,"参数无效","请填写页面名称，并使用 #RRGGBB 格式的背景色。");return;
        }
        doc.configurePage(name->text(),bg->text(),initial->isChecked(),{width->value(),height->value()});
        dialog.accept();
    });
    dialog.exec();
}

void Window::setupProperties(){
    auto scroll=new QScrollArea;scroll->setWidgetResizable(true);scroll->setFrameStyle(QFrame::NoFrame);
    properties=new QWidget;properties->setObjectName("propertyPane");
    auto layout=new QVBoxLayout(properties);
    selectedName=new QLabel;selectedName->setObjectName("documentName");layout->addWidget(selectedName);
    selectedName->setWordWrap(true);
    instanceLabel=new QLabel;instanceLabel->setProperty("muted",true);instanceLabel->setWordWrap(true);layout->addWidget(instanceLabel);
    propertyTabs=new QTabBar;propertyTabs->setObjectName("propertyTabs");
    propertyTabs->addTab("设计");propertyTabs->addTab("数据");propertyTabs->addTab("事件");layout->addWidget(propertyTabs);
    contentButton=button("编辑内容",layout);contentButton->setObjectName("editControl");
    connect(contentButton,&QPushButton::clicked,this,&Window::editControl);
    layoutButton=button("容器布局",layout);connect(layoutButton,&QPushButton::clicked,this,[this]{changeLayout(false);});
    detachButton=button("解除组件关联",layout);connect(detachButton,&QPushButton::clicked,&doc,&Document::detachComponent);
    auto publishBar=new QHBoxLayout;layout->addLayout(publishBar);
    publishButton=button("更新定义",publishBar);resetButton=button("恢复默认值",publishBar);
    connect(resetButton,&QPushButton::clicked,&doc,&Document::clearOverride);
    connect(publishButton,&QPushButton::clicked,this,[this]{
        auto owner=doc.instanceParent(doc.selection());
        auto paths=doc.componentUsers(doc.widgetById(owner).value("componentId").toString());
        if(QMessageBox::question(this,"更新组件定义",QString("将此子项的修改应用到 %1 个实例，保留其他实例的局部覆写。\n%2")
            .arg(paths.size()).arg(paths.mid(0,10).join("\n")))==QMessageBox::Yes)doc.publishOverride();
    });
    auto searchBar=new QHBoxLayout;layout->addLayout(searchBar);
    search=new QLineEdit;search->setPlaceholderText("搜索属性");search->setClearButtonEnabled(true);searchBar->addWidget(search,1);
    auto favOnly=new QCheckBox("收藏");favOnly->setToolTip("只看收藏的属性");favOnly->setObjectName("favOnly");searchBar->addWidget(favOnly);
    search->setObjectName("propertySearch");
    connect(search,&QLineEdit::textChanged,this,&Window::filter);
    fields=new QFormLayout;fields->setFieldGrowthPolicy(QFormLayout::AllNonFixedFieldsGrow);
    fields->setLabelAlignment(Qt::AlignLeft|Qt::AlignVCenter);
    fields->setVerticalSpacing(7);
    layout->addLayout(fields);
    QSettings settings;
    for(const auto &key:settings.value("favorites").toStringList())pinned.insert(key);
    QString category;
    auto section=[this,&category](QString title){
        category=title;auto header=new QToolButton;sections.insert(title,header);
        header->setProperty("section",true);header->setCheckable(true);
        header->setSizePolicy(QSizePolicy::Expanding,QSizePolicy::Fixed);
        header->setChecked(QSettings().value("expanded/"+title,title!="弹性尺寸").toBool());
        fields->addRow(header);
        connect(header,&QToolButton::toggled,this,[this,title](bool on){
            QSettings().setValue("expanded/"+title,on);filter();
        });
    };
    auto field=[this,&category](QString key,QString name,QWidget *widget){
        auto group=new QWidget;auto row=new QHBoxLayout(group);row->setContentsMargins(0,0,0,0);
        auto star=new QToolButton;star->setText("★");star->setCheckable(true);star->setChecked(pinned.contains(key));
        star->setProperty("favorite",true);widget->setProperty("sectionName",category);
        star->setToolTip("收藏此属性");favorites.insert(key,star);row->addWidget(widget,1);row->addWidget(star);
        fields->addRow(name,group);widget->setObjectName(key);inputs.insert(key,widget);
        widget->setProperty("label",name);widget->setProperty("row",fields->rowCount()-1);
        connect(star,&QToolButton::toggled,this,[this,key](bool checked){
            if(checked)pinned.insert(key);else pinned.remove(key);
            QSettings().setValue("favorites",QStringList(pinned.begin(),pinned.end()));filter();
        });
    };
    for(const QString &key:QStringList{"canvasVisible","initialHidden"}){
        auto flag=new QCheckBox;field(key,key=="canvasVisible"?"画布可见":"初始隐藏",flag);
        flag->setToolTip(key=="canvasVisible"?"编辑时在画布上显示控件":"在首次有效显隐信号到达前隐藏控件");
        connect(flag,&QCheckBox::toggled,this,[this,key](bool checked){if(!updating&&!doc.changeWidget({{key,checked}}))refreshSelection();});
    }
    for(auto key:{"text","bg","fg"}){
        if(QString(key)=="bg")section("外观");
        auto input=new QLineEdit;
        field(key,QString(key)=="text"?"文字":QString(key)=="bg"?"背景色":"前景色",input);
        connect(input,&QLineEdit::editingFinished,this,[this,key,input]{
            if(updating)return;
            if(!doc.changeWidget({{key,input->text()}}))refreshSelection();
        });
    }
    const QMap<QString,QString> names{{"x","水平偏移"},{"y","垂直偏移"},{"w","宽度"},{"h","高度"},{"fontSize","字号"},{"radius","圆角"},{"opacity","背景透明度"}};
    for(const QString &key:QStringList{"fontSize","radius","opacity","x","y","w","h"}){
        if(key=="x")section("位置与尺寸");
        auto box=(key=="x"||key=="y")?integer(-32768,32767):
          key=="fontSize"?integer(6,128):key=="radius"?integer(0,2048):key=="opacity"?integer(0,255):integer(1,4096);
        field(key,names.value(key),box);
        connect(box,&QSpinBox::valueChanged,this,[this,key](int value){if(!updating&&!doc.changeWidget({{key,value}}))refreshSelection();});
    }
    auto ax=choices({{"左侧","start"},{"水平居中","center"},{"右侧","end"}});
    auto ay=choices({{"顶部","start"},{"垂直居中","center"},{"底部","end"}});
    field("anchorX","横向锚点",ax);field("anchorY","纵向锚点",ay);
    for(auto combo:{ax,ay})connect(combo,&QComboBox::activated,this,[this,ax,ay]{
        if(!doc.setAnchor(ax->currentData().toString(),ay->currentData().toString()))refreshSelection();
    });
    section("弹性尺寸");
    for(const QString &key:QStringList{"widthPercent","heightPercent","grow"}){
        auto box=integer(0,100);box->setSpecialValueText("不启用");
        if(key!="grow")box->setSuffix("%");
        field(key,key=="widthPercent"?"相对宽度":key=="heightPercent"?"相对高度":"伸展权重",box);
        connect(box,&QSpinBox::valueChanged,this,[this,key](int n){if(!updating&&!doc.changeWidget({{key,n}}))refreshSelection();});
    }
    category.clear();
    auto textBinding=choices({{"设计文字",""},{"温度读数","temperature"}});field("textSignal","显示内容",textBinding);
    connect(textBinding,&QComboBox::activated,this,[this,textBinding]{doc.changeWidget({{"textSignal",textBinding->currentData().toString()}});});
    signal=sources();action=actionsList();
    field("visibleSignal","显隐信号",signal);field("action","点击动作",action);
    auto targetPage=new QComboBox;field("target","目标页面",targetPage);
    targetPage->setProperty("tab",2);
    connect(targetPage,&QComboBox::activated,this,[this,targetPage]{
        if(updating||action->currentData()!="push")return;
        if(!drafts.contains(draftKey())){
            if(!doc.changeWidget({{"target",targetPage->currentData().toString()}}))refreshDraft();
        }else{
            drafts[draftKey()].patch["target"]=targetPage->currentData().toString();
            refreshDraft();advanced->show();advanced->raise();
        }
    });
    textBinding->setProperty("tab",1);signal->setProperty("tab",1);action->setProperty("tab",2);
    noResults=new QLabel;noResults->setProperty("muted",true);noResults->setWordWrap(true);layout->addWidget(noResults);
    connect(propertyTabs,&QTabBar::currentChanged,this,[this,scroll,favOnly]{
        search->clear();favOnly->setChecked(false);filter();scroll->verticalScrollBar()->setValue(0);
    });
    connect(favOnly,&QCheckBox::toggled,this,&Window::filter);
    advancedButton=button("展开事件与数据配置",layout);
    connect(advancedButton,&QPushButton::clicked,this,[this]{advanced->show();advanced->raise();refreshDraft();});
    layout->addStretch();scroll->setWidget(properties);
    inspection=new QStackedWidget;inspection->addWidget(scroll);
    auto monitor=new QWidget;auto info=new QVBoxLayout(monitor);info->setSpacing(7);info->setContentsMargins(16,16,16,14);
    auto readout=[info](QString title,QLabel **heading=nullptr){
        auto caption=new QLabel(title);caption->setProperty("caption",true);info->addWidget(caption);
        if(heading)*heading=caption;
        auto value=new QLabel;value->setProperty("monitor",true);value->setWordWrap(true);
        value->setTextFormat(Qt::PlainText);info->addWidget(value);return value;
    };
    sessionPage=readout("当前页面");sessionValue=readout("模拟输入",&valueCaption);
    videoProgress=new QProgressBar;
    videoProgress->setObjectName("videoProgress");videoProgress->setAccessibleName("视频进度");
    videoProgress->setTextVisible(false);videoProgress->setFixedHeight(6);videoProgress->hide();
    info->addWidget(videoProgress);
    sessionRequest=readout("设备请求",&requestCaption);
    info->addStretch();
    editSample=button("修改模拟数据",info);
    connect(editSample,&QPushButton::clicked,this,[this]{live->show();live->raise();});
    connect(button("暂停编辑    F5",info),&QPushButton::clicked,this,&Window::simulation);
    inspection->addWidget(monitor);
    auto hint=new QLabel(editingDefinition?"点选组件子项查看属性\n\n可在控件库中添加子项\n在布局菜单中编组和调整顺序":
        "选择控件以编辑属性\n\n按住 Ctrl 多选");
    hint->setProperty("muted",true);
    hint->setAlignment(Qt::AlignCenter);inspection->addWidget(hint);
    right=dock(this,"inspector","控件属性",Qt::RightDockWidgetArea,inspection);right->setMinimumWidth(280);
    filter();
}
void Window::filter(){
    const QString term=search->text().trimmed();
    bool only=properties->findChild<QCheckBox*>("favOnly")->isChecked();
    const int tab=propertyTabs->currentIndex();
    const bool all=only||!term.isEmpty();
    int count=0;
    for(auto i=sections.begin();i!=sections.end();++i){
        i.value()->setText((i.value()->isChecked()?QString("−  "):QString("+  "))+i.key());
        fields->setRowVisible(i.value(),!all&&tab==0);
    }
    for(auto w:inputs){
        const auto section=sections.value(w->property("sectionName").toString());
        const bool favorite=pinned.contains(w->objectName());
        const bool matches=w->property("label").toString().contains(term)||w->objectName().contains(term,Qt::CaseInsensitive)||
            w->property("sectionName").toString().contains(term)||w->toolTip().contains(term);
        const bool show=(all||tab==w->property("tab").toInt())&&!w->property("irrelevant").toBool()&&
            (!only||favorite)&&matches&&(!section||section->isChecked()||favorite||all);
        fields->setRowVisible(w->property("row").toInt(),show);
        count+=show;
    }
    noResults->setVisible(count==0);
    if(!count)noResults->setText(only&&term.isEmpty()?"点亮属性右侧的星标即可收藏":"没有匹配的属性");
    advancedButton->setVisible(!all&&tab!=0);
}
QString Window::draftKey() const{return doc.pageId()+"/"+doc.selection();}
void Window::setupAdvanced(){
    auto panel=new QWidget;auto row=new QHBoxLayout(panel);
    draftLabel=new QLabel;row->addWidget(draftLabel);
    draftSignal=sources();draftAction=actionsList();draftTarget=new QComboBox;
    // Both selectors refer to the same page list. The inspector allows
    // editing an existing jump without opening the full draft panel.
    auto target=qobject_cast<QComboBox*>(inputs["target"]);
    target->setModel(draftTarget->model());
    target->setSizeAdjustPolicy(QComboBox::AdjustToMinimumContentsLengthWithIcon);
    draftSignal->setObjectName("draftSignal");draftAction->setObjectName("draftAction");
    for(auto w:{draftSignal,draftAction,draftTarget})row->addWidget(w,1);
    auto save=button("应用",row);auto cancel=button("放弃",row);
    advanced=dock(this,"configuration","事件与数据配置",Qt::BottomDockWidgetArea,panel);advanced->hide();
    auto draft=[this](QComboBox *sender){
        if(updating||doc.selection().isEmpty())return;
        auto key=draftKey();
        auto patch=drafts.value(key).patch;
        if(sender==signal||sender==draftSignal)patch["visibleSignal"]=sender->currentData().toString();
        if(sender==action||sender==draftAction||sender==draftTarget){
            QString act=sender==draftTarget?draftAction->currentData().toString():sender->currentData().toString();
            patch["action"]=act;patch["target"]=act=="push"?draftTarget->currentData().toString():QString();
        }
        if(!drafts.contains(key) && (sender==signal || (sender==action && patch["action"]!="push"))){
            doc.changeWidget(patch);
            return;
        }
        drafts[key]={patch,doc.revision()};
        advanced->show();advanced->raise();refreshDraft();
    };
    for(auto combo:{signal,action,draftSignal,draftAction,draftTarget})
        connect(combo,&QComboBox::activated,this,[combo,draft]{draft(combo);});
    connect(save,&QPushButton::clicked,this,[this]{
        auto key=draftKey();
        if(!drafts.contains(key))return;
        if(drafts[key].revision!=doc.revision()){
            drafts[key].revision=doc.revision();refreshDraft();status("工程已变化，请核对后再次应用。");return;
        }
        const auto patch=drafts[key].patch;
        auto target=doc.selectedWidget();
        for(auto i=patch.begin();i!=patch.end();++i)target[i.key()]=i.value();
        if(doc.changeWidget(patch)||target==doc.selectedWidget())drafts.remove(key);
        refreshDraft();
    });
    connect(cancel,&QPushButton::clicked,this,[this]{drafts.remove(draftKey());refreshDraft();});
}
void Window::refreshDraft(){
    QScopedValueRollback<bool> guard(updating,true);
    auto w=doc.selectedWidget();const QString key=draftKey();
    bool dirty=drafts.contains(key);
    QJsonObject patch=drafts.value(key).patch;
    for(auto i=patch.begin();i!=patch.end();++i)w[i.key()]=i.value();
    for(auto c:{signal,draftSignal})choose(c,w["visibleSignal"].toString());
    for(auto c:{action,draftAction})choose(c,w["action"].toString());
    choose(draftTarget,w["target"].toString());
    if(draftTarget->currentIndex()<0)draftTarget->setCurrentIndex(0);
    draftTarget->setEnabled(w["action"]=="push");
    auto target=qobject_cast<QComboBox*>(inputs["target"]);
    target->setCurrentIndex(w["action"]=="push"?draftTarget->currentIndex():-1);
    target->setEnabled(w["action"]=="push"&&w["type"]=="button");
    const auto name=w.isEmpty()?QString():layerName(w);
    draftLabel->setTextFormat(Qt::PlainText);selectedName->setTextFormat(Qt::PlainText);
    draftLabel->setText(dirty?"未应用 · "+name:name);
    selectedName->setText(w.isEmpty()?"请在画布上选择控件":name+(dirty?"  ·  有草稿":""));
    if(doc.selections().size()>1)selectedName->setText(QString("已选 %1 项 · 编辑 %2").arg(doc.selections().size()).arg(name));
    if(!w.isEmpty())selectedName->setToolTip(key);
    advanced->widget()->setEnabled(!w.isEmpty()&&doc.mode()!=Document::Running);
}

void Window::setupData(){
    auto panel=new QWidget;auto layout=new QVBoxLayout(panel);
    auto controls=new QHBoxLayout;layout->addLayout(controls);
    manualTemp=integer(-200,1000);manualTemp->setSuffix(" °C");manualTemp->setObjectName("temperature");
    auto tri=[](){return choices({{"无数据",""},{"关","off"},{"开","on"}});};
    manualAlarm=tri();manualDoor=tri();manualAlarm->setObjectName("alarm");manualDoor->setObjectName("door");
    controls->addWidget(manualTemp);controls->addWidget(new QLabel("高温告警"));controls->addWidget(manualAlarm);
    controls->addWidget(new QLabel("门开告警"));controls->addWidget(manualDoor);
    auto reply=button("模拟确认回执",controls);reply->setObjectName("reply");
    connect(reply,&QPushButton::clicked,this,[this]{
        if(!confirmation->property("waiting").toBool()){status("没有待确认的设备请求。");return;}
        confirmation->setProperty("waiting",false);confirmation->setText("设备已关闭告警");
        auto sample=doc.sample();sample.alarm=false;doc.setSample(sample);
    });
    confirmation=new QLabel("等待界面事件");controls->addWidget(confirmation,1);
    auto manual=[this]{
        if(updating)return;
        auto flag=[](QComboBox *c)->std::optional<bool>{if(!c->currentIndex())return {};return c->currentIndex()==2;};
        play->setChecked(false);
        doc.setSample({manualTemp->value(),flag(manualAlarm),flag(manualDoor)});
    };
    connect(manualTemp,&QSpinBox::valueChanged,this,manual);
    connect(manualAlarm,&QComboBox::activated,this,manual);connect(manualDoor,&QComboBox::activated,this,manual);
    auto content=new QHBoxLayout;layout->addLayout(content);
    samples=new QTableWidget(0,3);samples->setObjectName("groups");
    samples->setHorizontalHeaderLabels({"温度 °C","高温告警","门开告警"});
    samples->horizontalHeader()->setSectionResizeMode(QHeaderView::Stretch);
    samples->verticalHeader()->setVisible(false);samples->setShowGrid(false);
    samples->setSelectionBehavior(QAbstractItemView::SelectRows);
    samples->setSelectionMode(QAbstractItemView::SingleSelection);
    samples->setMinimumHeight(100);samples->setMaximumHeight(160);
    content->addWidget(samples,1);
    auto groups=new QVBoxLayout;content->addLayout(groups);
    auto append=[this]{
        if(samples->rowCount()>=64)return;
        int row=samples->rowCount();samples->insertRow(row);
        auto v=doc.sample();
        samples->setItem(row,0,new QTableWidgetItem(QString::number(v.temperature)));
        for(int k=1;k<3;++k){auto item=new QTableWidgetItem;item->setFlags(Qt::ItemIsEnabled|Qt::ItemIsSelectable|Qt::ItemIsUserCheckable);
            item->setCheckState((k==1?v.alarm:v.door).value_or(false)?Qt::Checked:Qt::Unchecked);
            samples->setItem(row,k,item);}
    };
    connect(button("+ 添加当前组",groups),&QPushButton::clicked,this,append);
    connect(button("移除选中组",groups),&QPushButton::clicked,this,[this]{
        if(samples->rowCount()>2&&samples->currentRow()>=0){samples->removeRow(samples->currentRow());sampleIndex=-1;}
    });
    connect(button("保存到工程",groups),&QPushButton::clicked,this,[this]{
        QJsonArray rows;
        for(int i=0;i<samples->rowCount();++i){
            bool ok=false;int t=samples->item(i,0)->text().toInt(&ok);
            if(!ok||t< -200||t>1000){status("温度须为 -200 至 1000 之间的整数。");return;}
            rows.append(QJsonObject{{"temperature",t},{"alarm",samples->item(i,1)->checkState()==Qt::Checked},
                                    {"door",samples->item(i,2)->checkState()==Qt::Checked}});
        }
        if(doc.mode()==Document::Running){status("请暂停后将模拟设置写入设计稿。");return;}
        doc.changeProject({{"simulation",QJsonObject{{"interval",interval->value()},{"groups",rows}}}});
        status("已应用模拟设置，保存工程后保留。正式 C 不含模拟组。");
    });
    auto timing=new QVBoxLayout;content->addLayout(timing);
    interval=integer(200,3600000);interval->setObjectName("interval");
    interval->setSuffix(" ms");interval->setSingleStep(100);timing->addWidget(interval);
    play=button("自动轮播",timing);play->setObjectName("play");play->setCheckable(true);
    connect(button("下一组",timing),&QPushButton::clicked,this,[this]{applySample(sampleIndex+1);});
    connect(samples,&QTableWidget::cellDoubleClicked,this,[this](int row,int col){if(col!=0)applySample(row);});
    connect(play,&QPushButton::toggled,this,[this](bool on){
        remaining=-1;cycle.stop();
        if(on&&doc.mode()==Document::Running){applySample(sampleIndex+1);cycle.start(interval->value());}
        updateMonitor();
    });
    connect(&cycle,&QTimer::timeout,this,[this]{if(doc.mode()==Document::Running){
        applySample(sampleIndex+1);cycle.setInterval(interval->value());
    }});
    connect(interval,&QSpinBox::valueChanged,this,[this](int ms){remaining=-1;if(cycle.isActive())cycle.setInterval(ms);});
    live=dock(this,"liveData","实时数据  ·  模拟设备",Qt::BottomDockWidgetArea,panel);
    live->hide();
    valueLabel=new QLabel;statusBar()->addWidget(valueLabel);
}
void Window::loadSamples(){
    play->setChecked(false);sampleIndex=-1;remaining=-1;
    auto simulator=doc.project()["simulation"].toObject();
    loadedSimulation=simulator;
    auto groups=simulator["groups"].toArray();
    if(groups.isEmpty())groups={QJsonObject{{"temperature",36}},QJsonObject{{"temperature",88},{"alarm",true}},
                               QJsonObject{{"temperature",88},{"door",true}}};
    interval->setValue(simulator["interval"].toInt(2000));
    samples->setRowCount(0);
    for(auto group:groups){
        const auto v=group.toObject();int row=samples->rowCount();samples->insertRow(row);
        samples->setItem(row,0,new QTableWidgetItem(QString::number(v["temperature"].toInt())));
        for(int k=1;k<3;++k){
            auto item=new QTableWidgetItem;item->setFlags(Qt::ItemIsEnabled|Qt::ItemIsSelectable|Qt::ItemIsUserCheckable);
            item->setCheckState(v[k==1?"alarm":"door"].toBool()?Qt::Checked:Qt::Unchecked);
            samples->setItem(row,k,item);
        }
    }
    if(doc.mode()==Document::Design){confirmations.clear();confirmation->setText("等待界面事件");}
}
void Window::applySample(int n){
    if(!samples->rowCount())return;
    int row=n%samples->rowCount();bool ok=false;
    int t=samples->item(row,0)->text().toInt(&ok);
    if(!ok||t< -200||t>1000){play->setChecked(false);status("模拟温度无效，轮播已停止。");return;}
    sampleIndex=row;samples->selectRow(row);
    doc.setSample({t,samples->item(row,1)->checkState()==Qt::Checked,samples->item(row,2)->checkState()==Qt::Checked});
}
void Window::displaySample(){
    QScopedValueRollback<bool> guard(updating,true);
    auto v=doc.sample();manualTemp->setValue(v.temperature);
    auto index=[](std::optional<bool> b){return b?(*b?2:1):0;};
    manualAlarm->setCurrentIndex(index(v.alarm));manualDoor->setCurrentIndex(index(v.door));
    valueLabel->setText(doc.project()["example"]=="album"?"  国漫影集":
        QString("  模拟设备    %1 °C    告警 %2  ").arg(v.temperature).arg(manualAlarm->currentText()));
    updateLinks();updateMonitor();
}
void Window::updateMonitor(){
    if(doc.mode()!=Document::Running)return;
    sessionPage->setText(doc.page()["name"].toString().trimmed());
    const bool album=doc.project()["example"]=="album";
    editSample->setVisible(!album);
    videoProgress->hide();
    valueCaption->setText(album?"浏览位置":"模拟输入");
    requestCaption->setText(album?"快捷键":"设备请求");
    if(album){
        const auto id=doc.widgetById("media").value("videoId").toString();
        const QStringList steps{"首页","作品","分类","详情"};
        sessionValue->setText(QString("%1 / 4    %2").arg(doc.stackDepth()).arg(steps.value(doc.stackDepth()-1)));
        if(!id.isEmpty())for(auto value:doc.project()["videos"].toArray()){
            const auto clip=value.toObject();
            if(clip["id"]!=id)continue;
            const int ms=clip["durationMs"].toInt();
            valueCaption->setText("视频播放");
            sessionValue->setText("静音循环    "+
                QTime::fromMSecsSinceStartOfDay(ms).toString(ms>=3600000?"hh:mm:ss":"mm:ss"));
            videoProgress->setRange(0,ms);videoProgress->setValue(0);videoProgress->show();
            break;
        }
        sessionRequest->setText("F5                 暂停或继续\nShift + F5     结束仿真");
        return;
    }
    auto origin=play->isChecked()?QString("轮播   %1 / %2").arg(sampleIndex+1).arg(samples->rowCount()):QString("当前读数");
    sessionValue->setText(QString("%1\n\n温度        %2 °C\n高温告警    %3\n门开告警    %4")
        .arg(origin).arg(doc.sample().temperature).arg(manualAlarm->currentText(),manualDoor->currentText()));
    sessionRequest->setText(confirmation->text());
}
void Window::refreshAll(){
    QScopedValueRollback<bool> guard(updating,true);
    if(loadedSimulation!=doc.project()["simulation"].toObject())loadSamples();
    updateLibrary();
    auto pg=doc.project()["pages"].toArray();
    version->setCurrentText(doc.version());depth->setValue(doc.project()["keepParents"].toInt());
    pages->clear();draftTarget->clear();
    for(auto item:pg){
        auto obj=item.toObject();auto name=obj["name"].toString(),id=obj["id"].toString();
        auto row=new QListWidgetItem(name,pages);row->setData(Qt::UserRole,id);
        row->setToolTip(name.trimmed());
        draftTarget->addItem(name,id);if(id==doc.pageId())pages->setCurrentItem(row);
    }
    filterPages();updateLinks();
    layers->setUpdatesEnabled(false);layers->clear();
    const auto items=doc.widgets();
    for(int i=items.size()-1;i>=0;--i){
        const auto w=items.at(i).toObject();
        auto id=w["id"].toString();
        auto display=QString(2*id.count('/'),' ')+layerName(w);
        auto item=new QListWidgetItem((w["canvasVisible"].toBool()?"":"◌ ")+display,layers);
        item->setToolTip(id);
        item->setData(Qt::UserRole,id);item->setData(Qt::UserRole+1,i);
    }
    layers->setUpdatesEnabled(true);
    refreshSelection();refreshTitle();
}
void Window::refreshSelection(){
    QScopedValueRollback<bool> guard(updating,true);
    const auto w=doc.selectedWidget();
    inspection->setCurrentIndex(doc.mode()==Document::Running?1:w.isEmpty()?2:0);
    updateMonitor();
    // The inspector is behind the empty-selection or simulation pane here.
    // Keep its field layout intact across a page switch for the next click.
    if(w.isEmpty()){
        layers->setCurrentRow(-1,QItemSelectionModel::Clear);
        refreshDraft();
        return;
    }
    if(doc.selections().size()>1||layers->selectedItems().size()!=1||!layers->currentItem()||
            layers->currentItem()->data(Qt::UserRole).toString()!=doc.selection()){
        layers->setCurrentRow(layers->count()-1-doc.selectedRow(),QItemSelectionModel::ClearAndSelect);
        if(doc.selections().size()>1){
            const auto ids=doc.selections();const QSet<QString> selected(ids.begin(),ids.end());
            for(int i=0;i<layers->count();++i)if(selected.contains(layers->item(i)->data(Qt::UserRole).toString()))
                layers->item(i)->setSelected(true);
        }
    }
    auto raw=doc.selection().contains('/')||w.contains("widthPercent")||w.contains("heightPercent")||w.contains("anchorX")||w.contains("anchorY")||doc.page().value("padding").toInt()||
        doc.page().value("layout").toString("absolute")!="absolute"?doc.sourceWidget(doc.selection()):w;
    for(auto i=inputs.begin();i!=inputs.end();++i){
        auto value=raw.value(i.key());
        if(auto input=qobject_cast<QLineEdit*>(i.value()))input->setText(value.toString());
        if(auto box=qobject_cast<QSpinBox*>(i.value()))box->setValue(value.toInt());
        if(auto flag=qobject_cast<QCheckBox*>(i.value()))flag->setChecked(value.toBool());
        if(auto combo=qobject_cast<QComboBox*>(i.value()))choose(combo,value.toString(i.key().startsWith("anchor")?"start":""));
    }
    action->setEnabled(w["type"]=="button");draftAction->setEnabled(w["type"]=="button");
    updateStructureTools();
    refreshDraft();
}
void Window::refreshTitle(){
    auto name=doc.path().isEmpty()?(doc.project()["example"]=="album"?QString("国漫影集"):QString("未命名工程")):QFileInfo(doc.path()).fileName();
    const auto title=doc.page()["name"].toString().trimmed();
    activePage->setText(" /  "+activePage->fontMetrics().elidedText(title,Qt::ElideRight,150));
    activePage->setToolTip(title);
    setWindowTitle((doc.dirty()?"* ":"")+name+"   ·   LVGL 界面设计器");
    const bool edit=doc.mode()!=Document::Running;
    undoAction->setEnabled(edit&&doc.undo.canUndo());redoAction->setEnabled(edit&&doc.undo.canRedo());
    stateLabel->setText(QString("%1 × %2    %3")
        .arg(doc.size().width()).arg(doc.size().height())
        .arg(doc.mode()==Document::Running?"仿真":doc.mode()==Document::Paused?"暂停编辑":"设计"));
}
void Window::refreshMode(){
    const bool run=doc.mode()==Document::Running,design=doc.mode()==Document::Design;
    right->setWindowTitle(run?"仿真监视":"控件属性");
    auto tabs=left->findChild<QTabWidget*>("navigatorTabs");
    if(run&&!tabs->tabBar()->isHidden()){
        previousTab=tabs->currentIndex();tabs->setCurrentIndex(0);tabs->tabBar()->hide();
    }else if(!run&&tabs->tabBar()->isHidden()){
        tabs->tabBar()->show();tabs->setCurrentIndex(previousTab);
    }
    left->setWindowTitle(run?"页面跳转":"工程");
    layerPanel->setVisible(!run);historyDepth->setVisible(!run&&!editingDefinition);
    pageTools->setVisible(!run);filterPages();
    pages->setVisible(!run);links->setVisible(run);
    for(auto a:designActions)a->setEnabled(design);
    version->setEnabled(!run);stopAction->setEnabled(!design);stayAction->setEnabled(!design);
    if(!editingDefinition){stopAction->setVisible(!design);stayAction->setVisible(!design);}
    runAction->setProperty("glyph",int(run?Glyph::Pause:Glyph::Play));
    runAction->setIcon(glyph(run?Glyph::Pause:Glyph::Play));
    runAction->setText(run?"暂停":design?"试运行":"继续");
    if(!run){
        if(cycle.isActive())remaining=cycle.remainingTime();
        cycle.stop();
    }else if(play->isChecked()){
        if(sampleIndex<0)applySample(0);
        cycle.start(remaining>=0?qMax(1,remaining):interval->value());remaining=-1;
    }
    if(design){
        remaining=-1;confirmation->setProperty("waiting",false);
        confirmation->setText("等待界面事件");
    }
    refreshTitle();refreshSelection();
}
void Window::simulation(){
    if(doc.mode()==Document::Running){doc.pause();return;}
    if(doc.mode()==Document::Design){
        originScroll={viewport->horizontalScrollBar()->value(),viewport->verticalScrollBar()->value()};
        confirmations.clear();confirmation->setText("等待界面事件");
    }
    if(!drafts.isEmpty())status("试运行仅使用已应用的设置。");
    doc.run();
}
void Window::stopSimulation(bool stay){
    doc.stop(stay);
    if(!stay){
        viewport->horizontalScrollBar()->setValue(originScroll.x());viewport->verticalScrollBar()->setValue(originScroll.y());
    }
}
void Window::status(const QString &text){statusBar()->showMessage(text,6500);}
bool Window::openPath(const QString &file){
    if(!canReplace())return false;
    QString err;
    if(!doc.open(file,&err)){QMessageBox::warning(this,"无法打开",err);return false;}
    drafts.clear();pageFilter->clear();loadSamples();refreshSelection();refreshTitle();return true;
}
bool Window::canReplace(){
    if(!drafts.isEmpty()&&QMessageBox::question(this,"未应用的配置","仍有绑定或事件草稿。放弃这些草稿？",
        QMessageBox::Yes|QMessageBox::Cancel,QMessageBox::Cancel)!=QMessageBox::Yes)return false;
    if(!doc.dirty())return true;
    auto answer=QMessageBox::question(this,"工程尚未保存","是否先保存当前工程？",
        QMessageBox::Save|QMessageBox::Discard|QMessageBox::Cancel,QMessageBox::Save);
    return answer==QMessageBox::Discard||(answer==QMessageBox::Save&&save(false));
}
bool Window::save(bool as){
    QString path=as?QString():doc.path();
    if(path.isEmpty()){
        QFileDialog dialog(this,"保存原生工程");
        dialog.setAcceptMode(QFileDialog::AcceptSave);
        dialog.setNameFilters({"紧凑工程 (*.lvgs)","兼容工程 (*.json)"});
        dialog.setDefaultSuffix("lvgs");
        dialog.selectFile(doc.path().isEmpty()?"界面工程":QFileInfo(doc.path()).completeBaseName());
        connect(&dialog,&QFileDialog::filterSelected,&dialog,[&](const QString &filter){
            dialog.setDefaultSuffix(filter.contains("*.json")?"json":"lvgs");
        });
        if(dialog.exec()!=QDialog::Accepted)return false;
        path=dialog.selectedFiles().value(0);
    }
    if(path.isEmpty())return false;
    QString err;
    if(!doc.save(path,&err)){QMessageBox::warning(this,"保存失败",err);return false;}
    refreshTitle();status(drafts.isEmpty()?"设计稿已保存":"设计稿已保存，尚未应用的配置草稿除外。");return true;
}
void Window::expireVerification(){
    if(checkResult=="尚未验证")return;
    stale=true;checked=false;checkResult="工程或模拟输入已改变，请重新验证。";
    checkLabel->setText("验证已过期");checkLabel->setToolTip(checkResult);
}
void Window::exportFiles(){
    const auto msg=checked?checkResult+"交互与动态过程尚未验证。":checkResult;
    if(QMessageBox::question(this,"导出 LVGL C",msg+"\n只导出已应用的设计，继续？")!=QMessageBox::Yes)return;
    QString out=QFileDialog::getExistingDirectory(this,"选择空目录或上次的独立导出目录");
    if(out.isEmpty())return;
    startExport(out);
}
void Window::startExport(const QString &out){
    if(out.isEmpty()||editingDefinition||exporting)return;
    exporting=true;
    exportAction->setEnabled(false);
    exportAction->setText("正在导出…");
    statusBar()->showMessage("正在后台导出当前设计…");
    // Copy-on-write snapshot. A later edit, undo, or project replacement
    // must not change the files being built or make this result look current.
    exportPool.start([this,out,project=doc.project(),revision=doc.revision()]{
        QString error;
        const bool ok=exportFirmware(project,out,&error);
        QMetaObject::invokeMethod(this,[this,out,revision,ok,error]{
            exporting=false;
            exportAction->setEnabled(true);
            exportAction->setText("导出 C");
            const bool pending=closeAfterExport;
            closeAfterExport=false;
            if(!ok){
                status("导出失败");
                QMessageBox::warning(this,"生成失败",error);
                return;
            }
            status((doc.revision()==revision?QString("生成完成："):QString("已导出开始时的设计，当前工程已变化："))+out+"/firmware");
            if(pending)close();
        },Qt::QueuedConnection);
    });
}
void Window::restoreLayout(){
    QSettings prefs;
    if(!prefs.contains("layout")){resizeDocks({left,right},{205,296},Qt::Horizontal);return;}
    restoreGeometry(prefs.value("geometry").toByteArray());restoreState(prefs.value("layout").toByteArray(),1);
    for(auto d:{left,right,advanced,live,resources}){
        if(!d)continue;
        if(!d->isFloating())continue;
        bool onScreen=false;
        for(auto *s:QApplication::screens())if(s->availableGeometry().contains(d->frameGeometry().center()))onScreen=true;
        if(!onScreen)d->setFloating(false);
    }
}
void Window::resizeEvent(QResizeEvent *event){
    QMainWindow::resizeEvent(event);
    if(!resources)return;
    // Keep both resource numbers and the version switch readable on small
    // windows. The live dock and verification menu still expose the details.
    valueLabel->setVisible(width()>=1100);
    checkLabel->setVisible(width()>=960);
}
void Window::closeEvent(QCloseEvent *event){
    if(exporting){
        closeAfterExport=true;
        statusBar()->showMessage("导出仍在进行，完成后将继续关闭窗口。");
        event->ignore();
        return;
    }
    if(!canReplace()){event->ignore();return;}
    QSettings prefs;prefs.setValue("geometry",saveGeometry());prefs.setValue("layout",saveState(1));
    event->accept();
}
}
