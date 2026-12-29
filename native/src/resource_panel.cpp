#include "resource_panel.h"
#include "document.h"
#include <QAction>
#include <QCheckBox>
#include <QGridLayout>
#include <QHeaderView>
#include <QLabel>
#include <QLineEdit>
#include <QMainWindow>
#include <QPainter>
#include <QSortFilterProxyModel>
#include <QStackedWidget>
#include <QStatusBar>
#include <QStyledItemDelegate>
#include <QTabBar>
#include <QTableView>
#include <QTextBrowser>
#include <QToolButton>

namespace studio {
namespace {
enum View {Controls,Pages,Assets,Advice,Details};
const QStringList fullTabs{"控件排行","页面排行","图片与字体","优化建议","用量明细"};
const QStringList shortTabs{"控件","页面","素材","建议","明细"};
enum Column {Object,Page,Flash,Ram,Explanation};
enum Role {SortValue=Qt::UserRole+1,Fraction};
QString sizeText(qint64 bytes){
    if(bytes<1024)return QString::number(bytes)+" B";
    const bool mib=bytes>=1024*1024;
    const double value=double(bytes)/(mib?1048576:1024);
    return QString::number(value,'f',value==qint64(value)?0:2)+(mib?" MiB":" KiB");
}
QString exact(qint64 bytes){return QString::number(bytes)+" 字节";}
QString delta(qint64 value,qint64 base){
    if(!base||value==base)return {};
    return QString(value>base?"  +":"  −")+sizeText(qAbs(value-base));
}
QLabel *plain(const QString &text,QWidget *parent=nullptr){
    auto label=new QLabel(text,parent);label->setTextFormat(Qt::PlainText);
    return label;
}
class AmountBar final : public QStyledItemDelegate {
public:
    using QStyledItemDelegate::QStyledItemDelegate;
    void paint(QPainter *p,const QStyleOptionViewItem &opt,const QModelIndex &index) const override{
        QStyledItemDelegate::paint(p,opt,index);
        const double ratio=index.data(Fraction).toDouble();
        if(ratio<=0)return;
        auto bar=opt.rect.adjusted(7,0,-7,-2);
        bar.setTop(bar.bottom()-2);
        bar.setWidth(qMax(2,qRound(bar.width()*ratio)));
        p->fillRect(bar,index.column()==Flash?QColor("#518ae2"):QColor("#22ab95"));
    }
};
}

// The table keeps only visible row indices. No QWidget per item, even in a
// project with thousands of resolved component children.
class UsageTable final : public QAbstractTableModel {
public:
    explicit UsageTable(QObject *parent):QAbstractTableModel(parent){}
    void reset(const QList<ResourceRow> &source,int mode,const QString &page,const QString &search){
        beginResetModel();
        rows=source;matches.clear();maxFlash=maxRam=1;view=mode;
        const auto term=search.trimmed();
        auto found=[&](const QString &s){return s.contains(term,Qt::CaseInsensitive);};
        for(int i=0;i<rows.size();++i){
            const auto &r=rows.at(i);
            if((mode==Pages)!=r.widgetId.isEmpty()||(!page.isEmpty()&&r.pageId!=page))continue;
            if(mode==Advice&&r.advice.isEmpty())continue;
            if(!term.isEmpty()&&!found(r.name)&&!found(r.pageName)&&!found(r.widgetId)&&
               !found(r.pageId)&&!found(r.detail)&&!found(r.advice))continue;
            matches.append(i);
            maxFlash=qMax(maxFlash,r.flash);maxRam=qMax(maxRam,r.ram);
        }
        endResetModel();
    }
    const ResourceRow &row(int i)const{return rows.at(matches.at(i));}
    int rowCount(const QModelIndex &parent={}) const override{return parent.isValid()?0:matches.size();}
    int columnCount(const QModelIndex &parent={}) const override{return parent.isValid()?0:5;}
    QVariant headerData(int col,Qt::Orientation direction,int role) const override{
        if(direction!=Qt::Horizontal)return {};
        if(role==Qt::TextAlignmentRole&&(col==Flash||col==Ram))return int(Qt::AlignCenter);
        if(role!=Qt::DisplayRole)return {};
        switch(col){
        case Object:return view==Pages?"页面":view==Assets?"资源":"控件";
        case Page:return view==Assets?"首次引用页面":"所属页面";
        case Flash:return "Flash";
        case Ram:return "RAM";
        default:return view==Advice?"优化建议与节省预估":"用量说明";
        }
    }
    QVariant data(const QModelIndex &i,int role) const override{
        if(!i.isValid())return {};
        const auto &r=row(i.row());
        const int col=i.column();
        const bool amount=col==Flash||col==Ram;
        const auto n=col==Flash?r.flash:r.ram;
        const auto note=view==Advice?r.advice:r.detail;
        if(role==Fraction&&amount)return double(n)/(col==Flash?maxFlash:maxRam);
        if(role==Qt::ToolTipRole){
            QString text=r.pageName+"  /  "+r.name+"\n"+r.pageId;
            if(!r.widgetId.isEmpty())text+="/"+r.widgetId;
            text+="\nFlash  "+exact(r.flash);
            if(view!=Assets)text+="    RAM  "+exact(r.ram);
            if(r.media)text+="\n完整像素数据  "+sizeText(r.media)+"，共享资源只在首处计入";
            if(!r.detail.isEmpty())text+="\n"+r.detail;
            if(!r.advice.isEmpty())text+="\n"+r.advice;
            return text.toHtmlEscaped().replace("\n","<br>");
        }
        if(role==Qt::TextAlignmentRole&&amount)return int(Qt::AlignCenter);
        if(role!=Qt::DisplayRole&&role!=SortValue)return {};
        if(amount)return role==SortValue?QVariant(n):QVariant(sizeText(n));
        return col==Object?r.name:col==Page?r.pageName:note;
    }
private:
    QList<ResourceRow> rows;
    QList<int> matches;
    qint64 maxFlash=1,maxRam=1;
    int view=Controls;
};

ResourcePanel::ResourcePanel(Document &source,QAction *verify,QMainWindow *window)
    :QDockWidget("资源分析",window),doc(source),monitor(source,this){
    setObjectName("resourceAnalysis");
    setAllowedAreas(Qt::TopDockWidgetArea|Qt::BottomDockWidgetArea);
    toggleViewAction()->setShortcut(QKeySequence("Ctrl+Shift+R"));
    auto panel=new QWidget;panel->setAutoFillBackground(true);
    auto layout=new QHBoxLayout(panel);
    layout->setContentsMargins(12,6,12,8);layout->setSpacing(14);
    auto left=new QWidget;left->setObjectName("usageSummary");
    auto metrics=new QGridLayout(left);metrics->setContentsMargins(12,9,12,10);
    metrics->setVerticalSpacing(8);metrics->setHorizontalSpacing(9);
    edition=plain("正在估算…");edition->setProperty("caption",true);
    metrics->addWidget(edition,0,0,1,2);
    auto metric=[&](int row,const QString &label,const char *id){
        auto amount=plain("—");amount->setObjectName(id);amount->setProperty("metric",true);
        amount->setAlignment(Qt::AlignRight|Qt::AlignVCenter);
        metrics->addWidget(plain(label),row,0);metrics->addWidget(amount,row,1);return amount;
    };
    flashValue=metric(1,"工程 Flash","estimatedFlash");
    ramValue=metric(2,"当前 RAM","estimatedRam");
    peakValue=metric(3,"峰值 RAM","estimatedPeak");
    metrics->setRowStretch(4,1);
    measured=plain("尚未编译");measured->setObjectName("measuredSize");
    measured->setProperty("caption",true);metrics->addWidget(measured,5,0,1,2);
    auto compile=new QToolButton;compile->setObjectName("resourceCompile");
    compile->setDefaultAction(verify);compile->setToolButtonStyle(Qt::ToolButtonTextOnly);
    compile->setSizePolicy(QSizePolicy::Expanding,QSizePolicy::Fixed);
    metrics->addWidget(compile,6,0,1,2);
    left->setMinimumWidth(244);layout->addWidget(left);
    auto body=new QVBoxLayout;body->setSpacing(5);layout->addLayout(body,1);
    auto tools=new QHBoxLayout;tools->setSpacing(8);body->addLayout(tools);
    tabs=new QTabBar;tabs->setObjectName("resourceTabs");tabs->setExpanding(false);
    for(const auto &title:fullTabs)tabs->addTab(title);
    // Give the tab bar spare space for the bold active title in both themes.
    tools->addWidget(tabs,1);
    currentOnly=new QCheckBox("仅当前页");currentOnly->setObjectName("resourceCurrent");
    tools->addWidget(currentOnly);
    search=new QLineEdit;search->setObjectName("resourceSearch");search->setPlaceholderText("搜索页面或控件");
    search->setClearButtonEnabled(true);search->setMaximumWidth(220);search->setMinimumWidth(96);
    tools->addWidget(search);
    content=new QStackedWidget;body->addWidget(content,1);
    model=new UsageTable(this);
    sorted=new QSortFilterProxyModel(this);sorted->setSourceModel(model);sorted->setSortRole(SortValue);
    table=new QTableView;table->setObjectName("resourceTable");table->setModel(sorted);
    table->setShowGrid(false);table->setSortingEnabled(true);
    table->setSelectionBehavior(QAbstractItemView::SelectRows);
    table->setSelectionMode(QAbstractItemView::SingleSelection);
    table->setEditTriggers(QAbstractItemView::NoEditTriggers);
    table->setWordWrap(false);table->setHorizontalScrollMode(QAbstractItemView::ScrollPerPixel);
    table->verticalHeader()->hide();table->verticalHeader()->setDefaultSectionSize(32);
    table->horizontalHeader()->setDefaultAlignment(Qt::AlignLeft|Qt::AlignVCenter);
    table->horizontalHeader()->setStretchLastSection(true);
    table->setColumnWidth(Object,132);table->setColumnWidth(Page,164);
    for(int col:{Flash,Ram}){
        table->setColumnWidth(col,112);
        table->setItemDelegateForColumn(col,new AmountBar(table));
    }
    table->setColumnWidth(Explanation,182);
    table->sortByColumn(Flash,Qt::DescendingOrder);
    content->addWidget(table);
    details=new QTextBrowser;details->setObjectName("usageDetails");
    details->setFrameStyle(QFrame::NoFrame);content->addWidget(details);
    auto empty=plain("");empty->setObjectName("resourceEmpty");empty->setAlignment(Qt::AlignCenter);
    empty->setProperty("muted",true);content->addWidget(empty);
    hint=plain("");hint->setProperty("caption",true);hint->setObjectName("resourceHint");
    hint->setSizePolicy(QSizePolicy::Ignored,QSizePolicy::Fixed);body->addWidget(hint);
    panel->setMinimumHeight(206);
    setWidget(panel);
    window->addDockWidget(Qt::BottomDockWidgetArea,this);
    hide();
    summary=new QToolButton;summary->setObjectName("resourceStatus");
    summary->setText("资源分析  ·  正在估算…");summary->setCursor(Qt::PointingHandCursor);
    summary->setCheckable(true);summary->setAccessibleName("资源分析");
    summary->setSizePolicy(QSizePolicy::Fixed,QSizePolicy::Fixed);
    window->statusBar()->addPermanentWidget(summary);
    connect(summary,&QToolButton::clicked,this,[this]{
        if(isVisible()&& !visibleRegion().isEmpty())hide();
        else {show();raise();if(isFloating())activateWindow();}
    });
    connect(this,&QDockWidget::visibilityChanged,this,[this](bool on){
        summary->setChecked(on);
        if(on&&dirty)populate();
    });
    connect(&monitor,&ResourceMonitor::updating,this,&ResourcePanel::markPending);
    connect(&monitor,&ResourceMonitor::updated,this,&ResourcePanel::refresh);
    connect(tabs,&QTabBar::currentChanged,this,&ResourcePanel::filter);
    connect(search,&QLineEdit::textChanged,this,&ResourcePanel::filter);
    connect(currentOnly,&QCheckBox::toggled,this,&ResourcePanel::filter);
    connect(table,&QTableView::activated,this,&ResourcePanel::activate);
    connect(&doc,&Document::modeChanged,this,[this]{
        if(isVisible()&&!monitor.pending())filter();
    });
    markPending();
}

void ResourcePanel::resizeEvent(QResizeEvent *event){
    QDockWidget::resizeEvent(event);
    if(compact==(width()<970))return;
    compact=width()<970;
    const auto &titles=compact?shortTabs:fullTabs;
    for(int i=0;i<titles.size();++i)tabs->setTabText(i,titles.at(i));
    table->setColumnWidth(Object,compact?90:132);
    table->setColumnWidth(Page,compact?108:164);
    for(int col:{Flash,Ram})table->setColumnWidth(col,compact?90:112);
    table->setColumnWidth(Explanation,compact?124:182);
    search->setMaximumWidth(compact?148:220);
}
void ResourcePanel::markPending(){
    const bool edit=revision!=doc.revision();
    if(serial!=doc.projectSerial()){
        compiledRevision=0;
        search->clear();currentOnly->setChecked(false);
    }
    summary->setText(edit?"资源分析  ·  正在估算…":
                     "资源分析    Flash ≈ "+sizeText(monitor.result().flash.total())+"    RAM …");
    summary->setToolTip("正在更新资源预估");
    edition->setText("LVGL "+doc.version()+"    正在估算…");
    if(edit)flashValue->setText("—");
    ramValue->setText("—");peakValue->setText("—");
    table->setEnabled(false);hint->setText("正在更新资源预估");
    if(edit){
        qobject_cast<QLabel*>(content->widget(2))->setText("正在分析…");
        content->setCurrentIndex(2);
    }
    presentCompiled();
}

void ResourcePanel::refresh(){
    const auto &result=monitor.result();
    const auto &ram=result.ram;
    const auto &flash=result.flash;
    if(!flash.error.isEmpty()){
        summary->setText("资源分析  ·  无法估算");summary->setToolTip(flash.error);
        edition->setText("无法估算");hint->setText(flash.error);
        qobject_cast<QLabel*>(content->widget(2))->setText("请检查工程资源");
        content->setCurrentIndex(2);dirty=false;return;
    }
    if(revision!=result.revision){
        const bool same=serial==result.serial;
        baselineFlash=same?previousFlash:0;
        baselinePeak=same?previousPeak:0;
        previousFlash=flash.total();previousPeak=ram.peak;
    }
    serial=result.serial;revision=result.revision;
    const auto total=sizeText(flash.total()),active=sizeText(ram.total()),peak=sizeText(ram.peak);
    summary->setText("资源分析    Flash ≈ "+total+"    RAM ≈ "+active);
    summary->setToolTip("当前页面及保留父页的预估 RAM，含视频缓冲。峰值约 "+peak+
                        "。\n点击展开明细，或按 Ctrl+Shift+R。");
    edition->setText("LVGL "+result.version+"   ·   32 位目标预估");
    auto amount=[](QLabel *label,qint64 value,const QString &change,const QString &note){
        label->setText(sizeText(value)+change);
        label->setToolTip((exact(value)+"\n"+note+(change.isEmpty()?QString():"\n较上次编辑"+change))
                          .toHtmlEscaped().replace("\n","<br>"));
    };
    amount(flashValue,flash.total(),delta(flash.total(),baselineFlash),"图片、动图、字体、代码与常量，跨页去重");
    amount(ramValue,ram.total(),{},"当前页、保留父页、常驻开销与一帧视频");
    amount(peakValue,ram.peak,delta(ram.peak,baselinePeak),ram.peakPath);
    presentCompiled();
    dirty=true;
    if(isVisible())populate();
}
void ResourcePanel::populate(){
    if(monitor.pending()||!monitor.result().flash.error.isEmpty())return;
    dirty=false;
    table->setEnabled(true);
    filter();
}
void ResourcePanel::filter(){
    const int view=tabs->currentIndex();
    const bool breakdown=view==Details;
    currentOnly->setVisible(view==Controls||view==Advice);
    search->setPlaceholderText(view==Assets?"搜索图片或字体":"搜索页面或控件");
    search->setVisible(!breakdown);
    if(monitor.pending()||dirty||!monitor.result().flash.error.isEmpty())return;
    if(breakdown){
        updateDetails();content->setCurrentIndex(1);
        hint->setText("预估不含板级显示缓冲与解码器。编译实测只覆盖生成模块。");
        return;
    }
    const auto &result=monitor.result();
    const bool single=currentOnly->isChecked()&&(view==Controls||view==Advice);
    if(view==Assets&&table->horizontalHeader()->sortIndicatorSection()==Ram)table->sortByColumn(Flash,Qt::DescendingOrder);
    model->reset(view==Assets?result.assets:result.rows,view,single?doc.pageId():QString(),search->text());
    table->setColumnHidden(Page,view==Pages);
    table->setColumnHidden(Ram,view==Assets);
    if(!model->rowCount()){
        auto empty=qobject_cast<QLabel*>(content->widget(2));
        empty->setText(!search->text().isEmpty()?"没有匹配项":view==Advice?"当前范围暂无优化建议":"当前范围没有控件");
        content->setCurrentIndex(2);
    }else content->setCurrentIndex(0);
    const QString action=doc.mode()==Document::Running?"双击暂停并定位":"双击定位";
    const auto info=view==Assets?"相同像素只计一次，字体按字号合并":view==Advice?"建议为单项试算，不会修改工程":view==Pages?
        "页面 RAM 不含常驻和父页":"共享资源在首次引用处计入 Flash";
    hint->setText(QString("%1 项    ·    %2    ·    %3").arg(model->rowCount()).arg(action,info));
}
void ResourcePanel::activate(const QModelIndex &index){
    if(!index.isValid()||monitor.pending()||doc.revision()!=revision)return;
    const auto item=model->row(sorted->mapToSource(index).row());
    emit locate(item.pageId,item.widgetId);
}
void ResourcePanel::setCompiled(quint64 rev,qint64 flash,qint64 ram,const QString &message){
    if(rev!=doc.revision())return;
    compiledRevision=rev;measuredFlash=flash;measuredRam=ram;measurementNote=message;
    presentCompiled();
    if(!monitor.pending()&&tabs->currentIndex()==Details)updateDetails();
}
void ResourcePanel::presentCompiled(){
    const bool current=compiledRevision==doc.revision();
    if(current&&measuredFlash>=0&&measuredRam>=0){
        measured->setText("实测 Flash   "+sizeText(measuredFlash)+"\n静态 RAM    "+sizeText(measuredRam));
        measured->setToolTip("主机生成模块 Flash / 静态 RAM\n"+exact(measuredFlash)+" / "+exact(measuredRam));
    }else{
        measured->setText(current?"编译数据不可用":compiledRevision&&serial==doc.projectSerial()?
                          "工程已变更，请重新核对":"尚无编译实测");
        measured->setToolTip(current?measurementNote:"逐页核对时统计生成模块 Flash 与静态 RAM");
    }
}
void ResourcePanel::updateDetails(){
    const auto &result=monitor.result();
    const auto &f=result.flash;
    const auto &r=result.ram;
    auto pair=[](const QString &title,qint64 value){
        return "<tr><td>"+title+"</td><td align='right'><b>"+sizeText(value)+"</b></td></tr>";
    };
    auto col=[](const QString &title,const QString &rows){
        return "<td width='48%' valign='top'><b>"+title+"</b><table width='100%' cellspacing='3'>"+rows+"</table></td>";
    };
    const QString flash=pair("静图与视频封面",f.images)+pair("动图全部帧",f.animations)+
        pair("字体字形",f.fonts)+pair("控件与页面常量",f.metadata)+pair("生成代码",f.code);
    const QString ram=pair("生成模块静态区",r.staticBytes)+pair("LVGL 常驻",r.resident)+
        pair("当前页对象",r.current)+pair("保留父页对象",r.parents)+pair("视频帧缓冲",r.video);
    QString html="<table width='100%' cellspacing='4'><tr>"+col("工程 Flash",flash)+
        "<td width='4%'></td>"+col("当前 RAM",ram)+"</tr></table>";
    html+="<p><b>预估峰值 "+sizeText(r.peak)+"</b>　"+r.peakPath.toHtmlEscaped()+"</p>";
    if(compiledRevision==revision&&measuredFlash>=0&&measuredRam>=0)
        html+="<p><b>主机编译实测</b>　Flash "+exact(measuredFlash)+"　静态 RAM "+exact(measuredRam)+
              "。主机指针宽度和链接方式与目标板不同，最终以目标板的链接映射文件为准。</p>";
    html+="<p>"+f.note.toHtmlEscaped()+"</p><p>"+r.note.toHtmlEscaped()+"</p>";
    details->setHtml(html);
}
}
