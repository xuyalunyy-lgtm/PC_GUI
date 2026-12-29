#include "appearance.h"

#include <QActionGroup>
#include <QApplication>
#include <QMenu>
#include <QPainter>
#include <QPainterPath>
#include <QSettings>
#include <QStyleHints>
#include <QToolButton>

namespace studio {
namespace {
QString preference(){
    auto mode=QSettings().value("appearance","system").toString();
    return mode=="dark"||mode=="light"?mode:QString("system");
}
}
bool darkAppearance(){
    static const bool fallback=qApp->palette().window().color().lightness()<128;
    const auto mode=preference();
    if(mode!="system")return mode=="dark";
    const auto scheme=qApp->styleHints()->colorScheme();
    if(scheme!=Qt::ColorScheme::Unknown)return scheme==Qt::ColorScheme::Dark;
    return fallback;
}

// Small vector marks use the same 20-unit grid at all display scales.
QIcon glyph(Glyph shape){
    QPixmap img(60,60);img.setDevicePixelRatio(3);img.fill(Qt::transparent);
    QPainter p(&img);p.setRenderHint(QPainter::Antialiasing);
    const bool dark=darkAppearance();
    QColor color(dark?"#c4cfe0":"#46556a");
    p.setPen(QPen(color,1.55,Qt::SolidLine,Qt::RoundCap,Qt::RoundJoin));
    switch(shape){
    case Glyph::Brand:
        p.setPen(Qt::NoPen);
        for(int i=0;i<3;++i){
            p.setBrush(QColor(i==0?"#4e94fa":i==1?"#2668e8":"#54c7b2"));
            p.drawRoundedRect(QRectF(1+i*6.5,i==1?1:i?5:8,4.8,i==1?18:i?14:11),2,2);
        }break;
    case Glyph::Save:
        p.drawPolygon(QPolygonF{{3,3},{14,3},{17,6},{17,17},{3,17}});
        p.drawRect(QRectF(6,10,8,7));p.drawLine(7,3,7,6);p.drawLine(7,6,12,6);break;
    case Glyph::Undo:
    case Glyph::Redo:{
        if(shape==Glyph::Redo){p.translate(20,0);p.scale(-1,1);}
        p.drawPolyline(QPolygonF{{7,3},{3,7},{7,11}});
        QPainterPath path;path.moveTo(3,7);path.lineTo(12,7);path.cubicTo(18,7,18,16,12,16);path.lineTo(9,16);
        p.drawPath(path);break;}
    case Glyph::Fit:
        for(int i=0;i<4;++i){p.drawPolyline(QPolygonF{{3,7},{3,3},{7,3}});p.translate(20,0);p.rotate(90);}break;
    case Glyph::Play:
        p.setPen(Qt::NoPen);p.setBrush(Qt::white);p.drawPolygon(QPolygonF{{5,3},{17,10},{5,17}});break;
    case Glyph::Pause:p.fillRect(5,4,3,12,Qt::white);p.fillRect(12,4,3,12,Qt::white);break;
    case Glyph::Stop:p.fillRect(5,5,10,10,QColor(dark?"#ff9893":"#bc4747"));break;
    case Glyph::Display:
        p.drawRoundedRect(QRectF(2,3,16,11),2,2);p.drawLine(10,14,10,17);p.drawLine(6,17,14,17);break;
    case Glyph::Page:
        p.drawPolygon(QPolygonF{{5,2},{12,2},{16,6},{16,18},{5,18}});
        p.drawPolyline(QPolygonF{{12,2},{12,6},{16,6}});p.drawLine(8,10,13,10);p.drawLine(8,13,12,13);break;
    case Glyph::Plus:p.drawLine(4,10,16,10);p.drawLine(10,4,10,16);break;
    case Glyph::More:p.setPen(Qt::NoPen);p.setBrush(color);for(int i:{4,10,16})p.drawEllipse(QPointF(i,10),1.4,1.4);break;
    case Glyph::Trash:
        p.drawLine(3,5,17,5);p.drawLine(8,2,12,2);p.drawPolyline(QPolygonF{{5,5},{6,17},{14,17},{15,5}});
        p.drawLine(9,8,9,14);p.drawLine(11,8,11,14);break;
    case Glyph::Data:p.drawLine(4,16,4,10);p.drawLine(10,16,10,3);p.drawLine(16,16,16,6);break;
    }
    p.end();return QIcon(img);
}

void applyAppearance(QWidget *window){
    const bool dark=darkAppearance();
    auto pick=[dark](const char *light,const char *night){return QColor(dark?night:light);};
    const QColor panel=pick("#ffffff","#1b212c"),field=pick("#f4f6f9","#232c3a"),
        edge=pick("#dce3ec","#333d4d"),text=pick("#1b283b","#edf2fa"),
        subtle=pick("#596980","#a9b7ca"),muted=pick("#8996a8","#73839a"),
        selected=pick("#e7f0ff","#263e62"),accent=pick("#1757bc","#91bfff");
    QPalette palette=qApp->palette();
    palette.setColor(QPalette::Window,panel);palette.setColor(QPalette::Base,panel);
    palette.setColor(QPalette::AlternateBase,field);palette.setColor(QPalette::Button,field);
    palette.setColor(QPalette::Highlight,selected);palette.setColor(QPalette::HighlightedText,accent);
    palette.setColor(QPalette::Light,panel);palette.setColor(QPalette::Mid,edge);
    palette.setColor(QPalette::Dark,muted);palette.setColor(QPalette::PlaceholderText,muted);
    for(auto role:{QPalette::Text,QPalette::WindowText,QPalette::ButtonText}){
        palette.setColor(role,text);palette.setColor(QPalette::Disabled,role,muted);
    }
    // Fusion draws native spin buttons, check marks, menus and the
    // non-editable combo box with the application palette.
    if(qApp->palette()!=palette)qApp->setPalette(palette);
    window->setPalette(palette);
    window->setProperty("isDark",dark);
    QString css=R"(
        QWidget {font-family:"Microsoft YaHei UI","Segoe UI";font-size:13px;color:$text}
        QMainWindow,QDockWidget,QDialog,QMenu,QMenuBar,QToolBar,QStatusBar,
        QWidget#firmwareSimulator,QWidget#propertyPane,QAbstractItemView {background:$panel}
        QMainWindow::separator,QSplitter::handle {background:$edge;width:1px;height:1px}
        QMainWindow::separator:hover,QSplitter::handle:hover {background:$accent}
        QDockWidget::title {background:$panel;padding:8px 11px;color:$subtle;border-bottom:1px solid $edge}
        QMenuBar {padding:2px 6px}
        QMenuBar::item {padding:4px 9px}
        QMenu {border:1px solid $edge;padding:4px}
        QMenu::item {padding:6px 24px;border-radius:4px}
        QMenu::separator {height:1px;background:$edge;margin:4px 6px}
        QMenu::item:selected,QMenuBar::item:selected {background:$selected;color:$accent}
        QToolBar {padding:6px 12px;spacing:4px;border:0;border-bottom:1px solid $edge}
        QToolBar::separator {width:1px;background:$edge;margin:5px 6px}
        QStatusBar {border-top:1px solid $edge;padding:3px 9px}
        QStatusBar::item {border:0}
        QToolButton#resourceStatus {color:$accent;font-weight:bold;font-size:12px;padding:5px 9px}
        QToolButton#resourceStatus:checked,QToolButton#resourceStatus:hover {background:$selected}
        QWidget#usageSummary {background:$field;border-radius:6px}
        QLabel[metric=true] {font-weight:bold}
        QLabel#estimatedFlash {color:$accent}
        QToolButton#resourceCompile {color:$accent;background:$selected;padding:5px 8px}
        QTableView#resourceTable {font-size:12px;background:$panel}
        QTableView#resourceTable::item:hover {background:$field}
        QTextBrowser#usageDetails {background:$panel;font-size:12px}
        QStatusBar QLabel,QLabel#simStatus,QLabel[muted=true] {color:$subtle;font-size:12px;padding:1px 6px}
        QTabWidget::pane {border:0}
        QTabBar::tab {padding:7px 10px;color:$subtle;border-bottom:2px solid $edge}
        QTabBar::tab:selected {color:$accent;border-bottom-color:$accent;font-weight:bold}
        QTabBar::tab:hover {background:$field}
        QAbstractItemView,QHeaderView::section,QTableCornerButton::section {border:0;outline:0;selection-color:$accent;selection-background-color:$selected}
        QHeaderView::section {background:$field;padding:5px}
        QListWidget::item {padding:6px 7px;border-radius:5px}
        QListWidget::item:hover,QTreeWidget::item:hover {background:$field}
        QListWidget::item:selected,QTreeWidget::item:selected {background:$selected;color:$accent}
        QLineEdit,QPlainTextEdit {background:$field;border:1px solid $edge;border-radius:5px;padding:5px 7px}
        QComboBox,QSpinBox {min-height:28px}
        QSpinBox QLineEdit {background:transparent;border:0;padding:0}
        QCheckBox::indicator {width:13px;height:13px;border-radius:3px;background:$field;border:1px solid $muted}
        QCheckBox::indicator:checked {background:#2563d9;border:2px solid $accent;width:11px;height:11px}
        QCheckBox::indicator:hover {border-color:$accent}
        QLineEdit:focus,QSpinBox:focus,QComboBox:focus,QPlainTextEdit:focus {border-color:$accent}
        QPushButton,QToolButton {background:$field;border:0;border-radius:5px;padding:6px 11px}
        QToolButton {background:transparent;padding:7px}
        QToolButton[compact=true]{padding:3px}
        QToolButton::menu-indicator {image:none}
        QToolButton:hover,QPushButton:hover,QToolButton:checked,QPushButton:checked {background:$selected;color:$accent}
        QToolButton#run {background:#2563d9;color:white;padding:7px 13px;font-weight:bold}
        QToolButton#run:hover {background:#184fb6}
        QToolButton#openSimulator {padding:7px 10px;border:1px solid $edge}
        QToolButton[favorite=true] {background:transparent;color:$muted;padding:3px}
        QToolButton[favorite=true]:checked {color:$accent}
        QToolButton[section=true] {background:$field;color:$subtle;text-align:left;padding:5px 8px}
        QScrollArea {border:0;background:$panel}
        QScrollBar:vertical {background:transparent;width:8px;margin:0}
        QScrollBar:horizontal {background:transparent;height:8px;margin:0}
        QScrollBar::handle {background:$edge;border-radius:4px;min-height:22px;min-width:22px}
        QScrollBar::handle:hover {background:$muted}
        QScrollBar::add-line,QScrollBar::sub-line {width:0;height:0;border:0}
        QScrollBar::add-page,QScrollBar::sub-page {background:transparent}
        QLabel[monitor=true] {padding:2px 0 13px 0}
        QLabel[caption=true] {color:$subtle;font-size:12px}
        QLabel#documentName,QLabel#pageTitle,QLabel#brand {font-weight:bold;font-size:14px}
        QLabel#brand {font-size:15px;padding-right:5px}
        QLabel#activePage {color:$subtle;padding:0 6px}
        QProgressBar {background:$field;border:0;border-radius:2px}
        QProgressBar::chunk {background:#427fe7;border-radius:2px}
        QWidget:disabled {color:$muted}
    )";
    css.replace("$panel",panel.name()).replace("$field",field.name()).replace("$edge",edge.name())
       .replace("$text",text.name()).replace("$subtle",subtle.name()).replace("$selected",selected.name())
       .replace("$muted",muted.name()).replace("$accent",accent.name());
    window->setStyleSheet(css);
}

void addAppearanceMenu(QMenu *view,QWidget *window){
    auto menu=view->addMenu("外观");
    auto group=new QActionGroup(menu);
    for(const auto &[mode,name]:QList<QPair<QString,QString>>{{"system","跟随系统"},{"light","浅色"},{"dark","深色"}}){
        auto action=menu->addAction(name);action->setObjectName("appearance_"+mode);
        action->setCheckable(true);action->setData(mode);group->addAction(action);
        action->setChecked(mode==preference());
    }
    auto refresh=[window]{
        applyAppearance(window);
        for(auto child:window->findChildren<QWidget*>("firmwareSimulator"))applyAppearance(child);
        for(auto action:window->findChildren<QAction*>()){
            const auto icon=action->property("glyph");
            if(icon.isValid())action->setIcon(glyph(Glyph(icon.toInt())));
        }
    };
    QObject::connect(group,&QActionGroup::triggered,view,[refresh](QAction *action){
        QSettings().setValue("appearance",action->data());refresh();
    });
    QObject::connect(qApp->styleHints(),&QStyleHints::colorSchemeChanged,view,[refresh]{
        if(preference()=="system")refresh();
    });
}
}
